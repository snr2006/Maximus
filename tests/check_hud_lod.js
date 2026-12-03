/* Test the shipped render loop against a paced display and a bursty delta stream. */
'use strict';
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const root = require('node:path').resolve(__dirname,'..');
const listeners = {}, scene = {canvas:{addEventListener(){}},dispose(){},resize(){}, setLOD(t){tiers.push(t);},
  render(){clock+=work;}}, tiers=[], callbacks = new Map();
const drawing = new Proxy({}, {get:() => () => {},set:() => true});
const orb = {dataset:{},clientWidth:160,clientHeight:160};
const canvas = {parentElement:orb,previousElementSibling:{}, getContext:() => drawing, addEventListener(){}};
let clock=0, work=.4, seq=0;
const window = {addEventListener:(k,f)=>{listeners[k]=f;},matchMedia:()=>({matches:false,addEventListener(){}}),
  createMaximusCore:()=>scene};
const context = {window,document:{hidden:false,documentElement:{},hasFocus:()=>true,addEventListener(){},
    getElementById:key=>key==='hud-core'?canvas:null},
  performance:{now:()=>clock},requestAnimationFrame:f=>{callbacks.set(++seq,f);return seq;},
  cancelAnimationFrame:id=>callbacks.delete(id),setTimeout:f=>f(),
  getComputedStyle:()=>({getPropertyValue:()=> '#fff'}), MutationObserver:class{observe(){} disconnect(){}}};
for (const file of ['telemetry.js','hud.js']) vm.runInNewContext(fs.readFileSync(root+'/ui/static/'+file,'utf8'),context);
let tick=0;
function advance(n) {for(let i=0;i<n;i++) {
  tick+=1000/60; clock=tick;
  assert.equal(callbacks.size,1); const pending=[...callbacks.values()]; callbacks.clear();
  for(const f of pending) f(tick);
}}
const metrics=window.__MAXIMUS_HUD_METRICS__;
for (const stage of ['listening','thinking','speaking','swarm_active','replay_active']) {
  listeners['maximus-stage']({detail:{stage}}); advance(65);
  assert.equal(metrics.active_stage,stage); assert.equal(orb.dataset.frameBudget,'60');
  assert(metrics.fps>=59 && metrics.fps<=61);
}
const prior=metrics.rendered_frames;
for(let i=0;i<5000;i++) listeners['maximus-swarm']({detail:{state:'running',active:1,total:256,completed:i%255}});
assert.equal(metrics.rendered_frames,prior); assert.equal(callbacks.size,1); advance(1);
assert.equal(orb.dataset.completedAgents,String(4999%255));
work=18; advance(40);
assert.equal(metrics.lod_tier,2); assert.equal(metrics.active_particles,96); assert.equal(orb.dataset.frameBudget,'60');
work=.4; advance(110);
assert.equal(metrics.lod_tier,0); assert.equal(metrics.active_particles,256);
assert.deepEqual(tiers,[1,2,1,0]);
console.log('Simulated 60 Hz display: all five active states, 5,000 coalesced updates and both LOD transitions passed.');
