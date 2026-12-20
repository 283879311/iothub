import serial, sys, time
port=sys.argv[1]; out=sys.argv[2]
s=serial.Serial(port,115200,timeout=0.2)
with open(out,'ab',buffering=0) as f:
    while True:
        b=s.read(4096)
        if b:
            f.write(b)
        else:
            time.sleep(0.01)
