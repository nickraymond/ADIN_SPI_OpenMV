# The SD card is mounted, so the N6 boots from /sdcard: run the demo on /flash.
exec(open("/flash/main.py").read())
