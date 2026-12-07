import threading,time,os
import ui2
from flask import redirect
ui2.W.add_url_rule("/","home",lambda: redirect("/ui"))
threading.Thread(target=lambda:ui2.U.mock.run(port=8791),daemon=True).start()
threading.Thread(target=lambda:ui2.U.vb2.app.run(port=8766),daemon=True).start()
time.sleep(1)
ui2.W.run(host="0.0.0.0",port=int(os.environ.get("PORT","7860")),threaded=True)
