import serial, time, sys
port = sys.argv[3] if len(sys.argv) > 3 else '/dev/ttyUSB0'
dur = float(sys.argv[1]) if len(sys.argv) > 1 else 15.0
out = sys.argv[2] if len(sys.argv) > 2 else '-'
s = serial.Serial(port, 115200, timeout=0.1)
s.setDTR(False); s.setRTS(True); time.sleep(0.1); s.setRTS(False); time.sleep(0.05)
s.reset_input_buffer()
end = time.time() + dur
data = bytearray()
while time.time() < end:
    b = s.read(4096)
    if b:
        data.extend(b)
        if out == '-':
            sys.stdout.buffer.write(b); sys.stdout.buffer.flush()
s.close()
if out != '-':
    open(out,'wb').write(data)
print(f'\n[capture] {len(data)} bytes -> {out}', file=sys.stderr)
