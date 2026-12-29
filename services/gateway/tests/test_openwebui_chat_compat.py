"""Open WebUI and other standard clients keep plain chat on the normal path.

Open WebUI sends its own tool declarations with ordinary messages. Those are
not SharedLLM's Raven tools and must not hijack a plain chat into the external
agent loop, which can end with an empty assistant message when the model emits
no tool call. Interactive standard chat should also outrank background work.
"""
from services.gateway import main as gateway_main
from services.gateway.messaging import PRIORITY_HIGH


def test_client_tools_do_not_enter_the_sharedllm_agent_loop():
    openwebui_body = {
        "model": "Qwen4-35B-A3B-GSQ-RCO-Q4_K_S",
        "messages": [{"role": "user", "content": "hello"}],
        "tools": [
            {"type": "function", "function": {"name": f"client_tool_{i}", "parameters": {}}}
            for i in range(32)
        ],
    }
    assert gateway_main._external_agent_opted_in(openwebui_body) is False
    assert gateway_main._external_agent_opted_in({**openwebui_body, "agentic": True}) is True
    assert gateway_main._external_agent_opted_in({**openwebui_body, "sharedllm_tools": True}) is True


def test_interactive_standard_chat_outranks_background_work():
    assert gateway_main._standard_chat_priority(True, None, {"messages": []}) == PRIORITY_HIGH
    assert gateway_main._standard_chat_priority(False, None, {"messages": []}) is None
    assert gateway_main._standard_chat_priority(True, {"run_id": "voice-1"}, {"messages": []}) is None
    assert gateway_main._standard_chat_priority(True, None, {"messages": [], "background": True}) is None
    assert gateway_main._standard_chat_priority(True, None, {"messages": [], "priority": 50}) is None
