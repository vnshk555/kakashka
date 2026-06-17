from graph.workflow import build_graph


import sys
from pathlib import Path
from datetime import datetime


class Tee:

    def __init__(self, *files):
        self.files = files

    def write(self, obj):
        for f in self.files:
            f.write(obj)
            f.flush()

    def flush(self):
        for f in self.files:
            f.flush()


Path("logs").mkdir(exist_ok=True)

log_name = (
    datetime.now()
    .strftime("logs/log_%Y%m%d_%H%M%S.txt")
)

log_file = open(
    log_name,
    "w",
    encoding="utf-8"
)

sys.stdout = Tee(
    sys.__stdout__,
    log_file
)

sys.stderr = Tee(
    sys.__stderr__,
    log_file
)

def main():
    app = build_graph()
    '''
    with open("graph.png", "wb") as f:
        f.write(app.get_graph().draw_mermaid_png())

    print("Граф сохранён в graph.png")
    '''
    query = input("Вопрос: ")

    result = app.invoke({
        "messages": [
            ("user", query)
        ]
    })


    print("\nОтвет:\n")
    print(
        result["messages"][-1].content
    )


if __name__ == "__main__":
    try:
        main()
    finally:
        log_file.close()

'''
найди мне основной оквэд и расшифровку для компании с инн 5443005705
'''