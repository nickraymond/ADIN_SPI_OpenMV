# n6_sd_serve.py -- serve the clips in /sdcard/<RUN>/ to the Spotter over TFTP, camera off (run by pi_sd_clip_power.py).
import csi, os, time
import n6_bm_node as nn
import n6_tftp

RUN = "clips"                 # replaced by the driver
DIR = "/sdcard/" + RUN


class Files:
    f = None

    def open(self, name):
        if "/" in name or name not in os.listdir(DIR):
            raise OSError(n6_tftp.E_NOTFOUND)
        if self.f:
            self.f.close()
        self.f = open(DIR + "/" + name, "rb")
        return os.stat(DIR + "/" + name)[6], self.read

    def read(self, off, n):
        self.f.seek(off)
        return self.f.read(n)


cam = csi.CSI()
cam.reset()
cam.shutdown(True)
print("SERVING", DIR, os.listdir(DIR))
nn.main(run_s=0, files=Files())
