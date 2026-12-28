"""Verify the installed distribution from a fresh working directory."""
import json
import os
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

def command(name, *args, cwd):
    suffix = ".exe" if os.name == "nt" else ""
    executable = Path(sysconfig.get_path("scripts")) / (name + suffix)
    return subprocess.run([str(executable), *map(str, args)], cwd=cwd, check=True, text=True, capture_output=True)

import http.client
import socket
from time import monotonic, sleep

def main():
    with tempfile.TemporaryDirectory() as folder:
        work=Path(folder)
        assert "1.0.0" in command("finance-kpi","--version",cwd=work).stdout
        for name in ("finance-kpi-demo","finance-kpi-qbo","finance-kpi-qbo-demo","finance-kpi-benchmark"):
            command(name,"--help",cwd=work)
        data=work/"inputs"
        db=work/"model.db"
        command("finance-kpi-demo","--out",data,"--rows","500","--months","3",cwd=work)
        command("finance-kpi","load-export","--db",db,"--detail",data/"detail.csv","--mapping",data/"mappings.csv","--control",data/"control.csv",cwd=work)
        snapshot=work/"qbo.csv"
        command("finance-kpi-qbo-demo","--output",snapshot,cwd=work)
        command("finance-kpi","load-snapshot","--db",db,"--snapshot",snapshot,"--source","sync",cwd=work)
        assert "PRIMARY KEY" in command("finance-kpi","explain","--db",db,cwd=work).stdout
        # Start the actual installed console script, then fetch its packaged web application.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        exe=Path(sysconfig.get_path("scripts"))/("finance-kpi.exe" if os.name=="nt" else "finance-kpi")
        server=subprocess.Popen([str(exe),"serve","--db",str(db),"--port",str(port)],cwd=work,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        def get(path):
            with __import__("contextlib").closing(http.client.HTTPConnection("127.0.0.1",port,timeout=2)) as conn:
                conn.request("GET",path)
                response=conn.getresponse()
                assert response.status==200, (path,response.status)
                return response.read()
        try:
            deadline=monotonic()+10
            while True:
                try:
                    assert b"Hide amounts" in get("/")
                    break
                except OSError:
                    if monotonic()>deadline or server.poll() is not None:
                        raise
                    sleep(.1)
            assert b"async function" in get("/dashboard.js")
            assert b".card" in get("/styles.css")
            scopes=json.loads(get("/api/scopes"))
            assert len(scopes)==9
            first=scopes[0]
            dash=json.loads(get("/api/dashboard?entity="+first["entity"]+"&period="+first["period"]))
            assert len(dash["current"]["metrics"])==14
        finally:
            server.terminate()
            server.wait(timeout=5)
        print("Installed export, QBO loopback, SQL and browser assets PASS")
if __name__=="__main__":
    main()
