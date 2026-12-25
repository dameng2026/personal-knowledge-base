"""Local HTTP adapter tests through the actual model router. No provider keys."""
from test_assistant_benchmark import main, user
import os
os.environ['NO_PROXY']='127.0.0.1,localhost'
import json
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from unittest.mock import patch

requests=[]

class Fake(BaseHTTPRequestHandler):
    def log_message(self,*args):
        return

    def do_POST(self):
        msg=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        requests.append(msg)
        if len(requests)==2:
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream" if msg.get("stream") else "application/json")
        self.end_headers()
        if not msg.get("stream"):
            self.wfile.write(json.dumps({"choices":[{"message":{"content":'["职业规划","副业发展"]'}}],
                              "usage":{"completion_tokens":14}}).encode())
            return
        text="PASS" if "独立复核" in msg["messages"][-1]["content"] else "建议先验证目标。"
        chunk={"choices":[{"delta":{"content":text},"finish_reason":"stop"}],"usage":{"completion_tokens":10}}
        self.wfile.write(("data: "+json.dumps(chunk)+"\n\ndata: [DONE]\n\n").encode())


with ThreadingHTTPServer(("127.0.0.1",0),Fake) as server:
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    with (patch.dict(main.llm.cfg,mode="local",local={"base_url":f"http://127.0.0.1:{server.server_port}","model":"mock"}),
            patch.object(main.retrieval,"search_rich_multi",return_value=[])):
        result=main.engine.chat(user,"我该继续上班还是做副业？",use_search=False)
        assert result["response"]=="建议先验证目标。",(len(requests),result["response"])
        assert len(requests)==4
        assert requests[0]["max_tokens"]<=512
        assert [x["thinking"]["type"] for x in requests]==["disabled","enabled","enabled","disabled"]
        assert requests[1]==requests[2] and "tools" not in requests[3]
        assert "本轮对话时间" in requests[2]["messages"][0]["content"]
        main.engine.chat(user,"我该继续上班还是做副业？",use_search=False,thinking=False)
        assert len(requests)==5 and requests[-1]["thinking"]["type"]=="disabled"
    server.shutdown()
print("Local HTTP: query planning, deep thinking, 503 recovery, tool-free review and fast mode passed")

