import asyncio,json,os,sys,websockets
CFG=os.environ.get("MECCANOID_CONFIG_DIR") or os.path.expanduser("~/meccanoid-brain-v2")
E=dict(l.strip().split("=",1) for l in open(os.path.join(CFG,"ha_pub.env")) if "=" in l and not l.startswith("#"))
URL=E.get("HA_URL","http://homeassistant.local:8123").replace("http","ws",1)+"/api/websocket"
async def call(msgs):
    async with websockets.connect(URL,max_size=None) as w:
        await w.recv(); await w.send(json.dumps({"type":"auth","access_token":E["HA_PUB_TOKEN"]})); a=json.loads(await w.recv())
        assert a["type"]=="auth_ok",a["type"]
        out=[]
        for i,m in enumerate(msgs,1):
            m["id"]=i; await w.send(json.dumps(m))
            while True:
                r=json.loads(await w.recv())
                if r.get("id")==i and r["type"]=="result": out.append(r); break
        return out
if __name__=="__main__": print(json.dumps(asyncio.run(call(json.loads(sys.argv[1])))))
