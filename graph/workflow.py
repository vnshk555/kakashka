import time
from typing import List
from langgraph.graph import (
    StateGraph,
    END,
    MessagesState,
)

# Убираем импорт ToolNode, так как используем свой узел
# from langgraph.prebuilt import ToolNode

from agent import create_llm
from tools.search import search
from tools.extract import extract_text
from tools.extract_okved import extract_okved

from langchain_core.messages import (
    HumanMessage,
    AIMessage,
    ToolMessage,
    SystemMessage
)

from prompts.system_prompt import SYSTEM_PROMPT

def print_message(msg):

    print("\n" + "="*80)

    if isinstance(msg, HumanMessage):
        print("USER")

    elif isinstance(msg, AIMessage):
        print("ASSISTANT")

    elif isinstance(msg, ToolMessage):
        print("TOOL RESULT")

    print("="*80)

    print(msg.content)

    if hasattr(msg, "tool_calls") and msg.tool_calls:
        print("\nTOOL CALLS:")
        print(msg.tool_calls)

from tools.decide_strategy import decide_fetch_strategy

tools = [search, extract_text, extract_okved, decide_fetch_strategy]
tools_dict = {t.name: t for t in tools}

llm = create_llm()
llm_with_tools = llm.bind_tools(tools)


def agent_node(state):

    print("\n\nCURRENT STATE")

    for msg in state["messages"]:
        print_message(msg)

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        *state["messages"]
    ]

    response = llm_with_tools.invoke(
        messages
    )

    print("\nMODEL RESPONSE")

    print_message(response)

    return {
        "messages": [response]
    }


def router(state: MessagesState):
    last_message = state["messages"][-1]

    if last_message.tool_calls:
        return "tools"

    return END


def sequential_tools_node(state: MessagesState):
    """
    Выполняет инструменты последовательно с задержками между вызовами,
    чтобы избежать блокировок поисковыми системами.
    """
    last_message = state["messages"][-1]
    tool_calls = last_message.tool_calls

    if not tool_calls:
        return {"messages": []}

    results = []
    for i, tool_call in enumerate(tool_calls):
        tool_name = tool_call["name"]
        tool = tools_dict.get(tool_name)
        if not tool:
            results.append(ToolMessage(
                content=f"Ошибка: инструмент {tool_name} не найден",
                tool_call_id=tool_call["id"]
            ))
            continue

        # Выполняем тул
        try:
            result = tool.invoke(tool_call["args"])
            results.append(ToolMessage(content=result, tool_call_id=tool_call["id"]))
        except Exception as e:
            results.append(ToolMessage(
                content=f"Ошибка при выполнении {tool_name}: {e}",
                tool_call_id=tool_call["id"]
            ))

        # Задержка между тулами, чтобы не спамить поисковики
        if i < len(tool_calls) - 1:
            if tool_name == "search":
                time.sleep(5)   # пауза 5 секунд между поисковыми запросами
            else:
                time.sleep(1)   # небольшая пауза для extract_*

    return {"messages": results}


def build_graph():
    workflow = StateGraph(MessagesState)

    workflow.add_node("agent", agent_node)
    workflow.add_node("tools", sequential_tools_node)   # заменяем ToolNode на последовательный

    workflow.set_entry_point("agent")
    workflow.add_conditional_edges("agent", router)
    workflow.add_edge("tools", "agent")

    return workflow.compile()