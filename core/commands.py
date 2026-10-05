from datetime import datetime
import os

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

    elif command == "clear":
        os.system("clear")
        return None

    return False
