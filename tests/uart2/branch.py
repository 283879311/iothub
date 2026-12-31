"""Keep the actual cmd.c dispatch for UART2. Exclude unrelated handlers."""
from pathlib import Path
cmd = Path("../../main/cmd.c").read_text()
start = '        } else if (!strcmp(m, "uart2.status")'
assert cmd.count(start) == 1
section = cmd[cmd.index(start):]
print(section[:section.index('        } else if (strcmp(m, "uart.send")')])
