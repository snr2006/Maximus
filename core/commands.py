from datetime import datetime
import sys

from core.identity import get_identity_response


def execute_command(command):
    identity_response = get_identity_response(command)
    if identity_response is not None:
        return identity_response
    command = command.lower()

    if command == "help":
        return """
Available Commands
------------------
time
date
clear
exit
who are you
who created you

Anything else is answered by the local LLM, which can
check system status and run safe shell commands.
"""

    elif command == "time":
        return datetime.now().strftime("%I:%M:%S %p")

    elif command == "date":
        return datetime.now().strftime("%d %B %Y")

    elif command.strip(' .?!') in {'system status', 'mac status'}:
        from utils.tools import execute_tool_call
        from utils.tool_runtime import run_tool
        return run_tool(lambda: execute_tool_call('get_system_status', {}), 'get_system_status')

    elif command == "clear":
        if sys.stdout.isatty():
            print("\033[2J\033[H", end="", flush=True)
        return None

    return False
