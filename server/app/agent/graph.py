"""每轮只规划一次，工具逐个消费待办队列，队列清空即结束。"""

from langgraph.graph import END, START, StateGraph

from app.agent.contracts import State
from app.agent.planner import decide
from app.agent.tools.executor import execute


def build_graph():
    graph = StateGraph(State)
    graph.add_node("plan", decide)
    graph.add_node("tool", execute)
    # 一次请求只进入规划节点一次。后续循环只执行工具，不会逐步重复调用模型。
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "tool")
    # 只有执行器会缩短 todo，新增工具也必须移除已执行的动作。
    graph.add_conditional_edges("tool", lambda state: "tool" if state["todo"] else END)
    return graph.compile()


graph = build_graph()
