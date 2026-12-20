import serial,threading,time
class UartRx:
    def __init__(self,port,baud=115200,write_timeout=10):
        self.ser=serial.Serial(port,baudrate=baud,bytesize=8,parity=serial.PARITY_NONE,stopbits=1,timeout=0,write_timeout=write_timeout)
        self.lock=threading.Lock(); self.cv=threading.Condition(self.lock)
        self.buf=bytearray(); self.chunks=[]; self.running=True
        self.thr=threading.Thread(target=self._run,daemon=True); self.thr.start()
    def _run(self):
        while self.running:
            try: b=self.ser.read(4096)
            except Exception: break
            if b:
                with self.cv:
                    self.buf.extend(b); self.chunks.append((time.time(),len(b),len(self.buf)))
                    self.cv.notify_all()
            else: time.sleep(0.001)
    def clear(self):
        with self.cv:
            self.buf.clear(); self.chunks.clear(); self.cv.notify_all()
    def wait_n(self,n,timeout):
        dl=time.time()+timeout
        with self.cv:
            while len(self.buf)<n and time.time()<dl:
                self.cv.wait(min(0.05,max(0,dl-time.time())))
            return bytes(self.buf)
    def tail_after(self,settle=1.2):
        time.sleep(settle)
        with self.cv: return bytes(self.buf)
    def close(self):
        self.running=False
        try: self.thr.join(1.0)
        except Exception: pass
        try: self.ser.close()
        except Exception: pass
