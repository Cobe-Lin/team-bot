"""Run traces: narration before tool calls and subagent tool trees."""

from helpers import make_bot, messages, open_dm, send, settle


def test_narration_moves_into_the_trace_and_subagent_calls_keep_their_parent(
    client, alice, fake
):
    bot = make_bot(client, alice)
    cid = open_dm(client, alice, bot["id"])["id"]
    send(client, alice, cid, "let me look\n!task explore\nall done")
    settle(client)
    reply = messages(client, alice, cid)[-1]
    assert reply["content"] == "echo: all done\n"
    task, child = reply["meta"]["tools"]
    assert task["name"] == "Task" and task["before"] == "echo: let me look"
    assert "parent" not in task
    assert child["parent"] == task["id"] and "before" not in child


def test_a_reply_ending_on_a_tool_call_keeps_its_last_narration(client, alice, fake):
    bot = make_bot(client, alice)
    cid = open_dm(client, alice, bot["id"])["id"]
    send(client, alice, cid, "checking\n!sh ls")
    settle(client)
    reply = messages(client, alice, cid)[-1]
    assert reply["content"] == "echo: checking"
    assert reply["meta"]["tools"][0]["before"] == "echo: checking"
