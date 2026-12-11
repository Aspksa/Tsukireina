"""Compare the exact 0.8 baseline with 0.9 using the same 100k fixture."""
import importlib.util
import json
import subprocess
import tempfile
import time
from pathlib import Path
import app

BASE="402454465142a87e7d3af9077dd2770f32bd2bef"
def load_baseline(root):
    path=root/"baseline.py"
    path.write_bytes(subprocess.check_output(["git","show",BASE+":app.py"]))
    spec=importlib.util.spec_from_file_location("atlas_baseline",path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def measure(fn,n):
    start=time.perf_counter()
    for _ in range(n): fn()
    return (time.perf_counter()-start)*1000/n

def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        old=load_baseline(root)
        data=[(app.SECTORS[i%10],f"Record {i}","Bulk") for i in range(100000)]
        results={}
        for name,module in [("before",old),("after",app)]:
            path=root/(name+".sqlite3")
            module.init_db(path)
            with module.database(path) as con:
                con.executemany("INSERT INTO records(sector,title,cluster) VALUES(?,?,?)",data)
            first=module.snapshot(path)
            cold=measure(lambda:module.snapshot(path),5)
            if name=="after":
                first=module.cached_status(path=path)
                fn=lambda:module.cached_status(first["revision"],path)
            else: fn=lambda:module.snapshot(path)
            result=fn()
            results[name]={"full_snapshot_ms":round(cold,3),"unchanged_poll_ms":round(measure(fn,20),3),
                "unchanged_json_bytes":len(json.dumps(result,ensure_ascii=False,separators=(",",":")).encode()),
                "search_ms":round(measure(lambda:module.search_records("Record 99999",path=path),5),3)}
        print("BASELINE_COMPARISON "+json.dumps(results),flush=True)
        assert results["after"]["unchanged_json_bytes"]<results["before"]["unchanged_json_bytes"]
        assert results["after"]["unchanged_poll_ms"]<results["before"]["unchanged_poll_ms"]
if __name__=="__main__":main()
