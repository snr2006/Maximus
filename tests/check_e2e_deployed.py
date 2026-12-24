"""Post-install checks for the ordered macOS audit, invoked via python -m tests.check_e2e_deployed."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from urllib import error, request
from zoneinfo import ZoneInfo

from core import backtest
from models import llm
from models.local_config import ENV_PATH
from tests.test_e2e_full_audit import (asyncio, audit_sample, check_export, exercise_pack, exercise_replay,
                                       EXPORT_ROOT, packet, PROJECT_ROOT, scratch)
from utils import processes
from utils.ipc import SOCKET_PATH


def model_check():
    configured = [line.partition('=')[2].strip().strip('"').strip("'") for line in
                  ENV_PATH.read_text(encoding='utf-8').splitlines() if line.partition('=')[0].strip() == 'LLM_MODEL']
    if len(configured) != 1:
        raise ValueError('Expected exactly one LLM_MODEL in .env')
    cli = shutil.which('ollama') or '/opt/homebrew/bin/ollama'
    env = dict(os.environ, OLLAMA_HOST='127.0.0.1:11434')
    listing = processes.run([cli,'list'],env=env,capture_output=True,text=True,timeout=10,check=True)
    names = [line.split()[0] for line in listing.stdout.splitlines()[1:] if line.strip()]
    if llm.MODEL not in names and llm.MODEL + ':latest' not in names:
        raise RuntimeError('Configured model was not returned by ollama list')
    client = request.build_opener(request.ProxyHandler({}))
    url = 'http://127.0.0.1:11434/'
    with client.open(url+'api/ps',timeout=4) as active:
        current = {row['name'] for row in json.load(active)['models']}
    loaded = llm.MODEL in current or llm.MODEL+':latest' in current
    body = {'model':llm.MODEL,'prompt':'Reply with the digit 1 only:','stream':False,
            'options':{'num_predict':1,'num_ctx':512,'temperature':0}}
    if not loaded:
        body['keep_alive'] = 0
    started = time.monotonic()
    with client.open(request.Request(url+'api/generate',data=json.dumps(body).encode(),
                                     headers={'Content-Type':'application/json'}),timeout=90) as response:
        answer = json.loads(response.read(16384))
    assert answer.get('done') is True and answer.get('eval_count') == 1 and answer.get('response','').strip(), answer
    return {'model':llm.MODEL,'env_model':configured[0],'ollama_list':True,'eval_count':1,
            'reply':answer['response'],'elapsed_s':round(time.monotonic()-started,2),'already_loaded':loaded}


def first_event(client, route, token):
    req = request.Request('http://127.0.0.1:8000'+route,headers={'X-Maximus-Token':token})
    with client.open(req, timeout=4) as response:
        assert response.getheader('Content-Type').startswith('text/event-stream')
        record = response.readline(8192).decode().strip()
    assert record.startswith('data: ')
    return json.loads(record[6:])


def service_status(label):
    job = f'gui/{os.getuid()}/{label}'
    state = processes.run(['launchctl','print',job],capture_output=True,text=True,timeout=5,check=True).stdout
    assert re.search(r'^\s*state = running$',state,re.M)
    for key,value in [('MAXIMUS_SILENT','1'),('MAXIMUS_TTS','0'),('MAXIMUS_DUCK','0')]:
        assert re.search(r'^\s*'+key+' => '+value+'$',state,re.M)
    pid = int(re.search(r'^\s*pid = (\d+)$',state,re.M)[1])
    rss = int(processes.run(['/bin/ps','-p',str(pid),'-o','rss='],capture_output=True,text=True,timeout=3,check=True).stdout)
    return {'pid':pid,'rss_mib':round(rss / 1024,2),'silent':1,'tts':0,'duck':0}


def live_check():
    from uuid import uuid4
    sid = 'audit-' + uuid4().hex
    deadline = time.monotonic()+12
    while True:
        try:
            assert packet(SOCKET_PATH,'swarm_snapshot',session_id=sid)['state']=='idle'
            break
        except (OSError,ValueError,AssertionError):
            if time.monotonic() >= deadline: raise
            time.sleep(.2)
    sample = audit_sample()
    with scratch() as temporary, scratch(backtest.REPORT_ROOT) as report_dir, scratch(EXPORT_ROOT) as export_dir:
        root = Path(temporary)
        result, updates = asyncio.run(exercise_pack(SOCKET_PATH,sid,controlled=False))
        report, size, final = asyncio.run(exercise_replay(SOCKET_PATH,root,Path(report_dir)))
        check_export(report,Path(export_dir))
        check_export(result,Path(export_dir))
        with processes.Popen(['/Applications/Maximus.app/Contents/MacOS/Maximus','--self-test'],
                             stdout=processes.PIPE,stderr=processes.DEVNULL,text=True) as native:
            try:
                out,_=native.communicate(timeout=22)
            finally:
                if native.poll() is None: processes.kill_and_reap(native)
        native_result=json.loads(out)
        assert native.returncode==0 and (native_result['status'],native_result['silent'],native_result['tts'])==('ok','1','0')
        installed=Path(native_result['resources'])
        for name in ('templates/chat.html','static/hud.js','static/hud-scene.js','static/replay.js','static/watchlist.js','static/reliability.js','static/stress.js','static/lead.js','static/pack.js',
                     'static/swarm.js','static/telemetry.js','static/chat.css'):
            assert (installed/name).read_bytes()==(PROJECT_ROOT/'ui'/name).read_bytes()
        client=request.build_opener(request.ProxyHandler({}))
        with client.open('http://127.0.0.1:8000/',timeout=5) as response:
            page=response.read(131072).decode()
        token=re.search(r'name="maximus-token" content="([^"]+)"',page)[1]
        try:
            with client.open('http://127.0.0.1:8000/api/replay',timeout=3):
                raise AssertionError('Unauthenticated telemetry accepted')
        except error.HTTPError as exc:
            try: assert exc.code==403
            finally: exc.close()
        assert first_event(client,'/api/replay',token)==final
        assert first_event(client,'/api/sessions/'+sid+'/swarm',token)==updates[-1]
        node = os.environ.get('MAXIMUS_TEST_NODE') or shutil.which('node') or str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node')
        env = dict(os.environ,TMPDIR=temporary,NODE_PATH=os.environ.get('NODE_PATH') or str(Path(node).resolve().parents[1]/'node_modules'))
        render = processes.run([node,str(PROJECT_ROOT/'tests/check_audit_live_hud.js'),sid,final['run_id'],
                                str(final['divergence_delta'])],env=env,capture_output=True,text=True,timeout=30)
        assert render.returncode==0, render.stderr
        assert not list((PROJECT_ROOT/'build/replay-workers').iterdir())
    assert not any(Path(p).exists() for p in [temporary,report_dir,export_dir])
    return {'timestamp':datetime.now(ZoneInfo('Asia/Kolkata')).isoformat(timespec='seconds'),
            'assistant':service_status('com.maximus.assistant'),'web':service_status('com.maximus.web'),
            'pressure_percent':round(100*sample.memory_pressure,2),'cpu_load':round(sample.cpu_load,3),
            'thermal_limit':sample.thermal_limit,'available_gib':round(sample.available_bytes/1024**3,2),
            'swarm_packets':len(updates),'aligned':updates[-1]['aligned'],'replay_packets':report['telemetry'],
            'max_graph_bytes':size,'historical_delta':final['divergence_delta'],'authenticated_sse':True,
            'deployed_webgl':True,'native_self_test':True,'temporary_artifacts_removed':True}


if __name__=='__main__':
    mode=argparse.ArgumentParser(description=__doc__)
    mode.add_argument('check',choices=('model','live'))
    try:
        print(json.dumps(model_check() if mode.parse_args().check=='model' else live_check(),indent=2),flush=True)
    finally:
        processes.terminate_children()
