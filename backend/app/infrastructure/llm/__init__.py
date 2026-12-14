"""Model providers behind one small interface: ask for one structured reply, get it checked.

Every task adapter (extraction, the support check, answers, counter-evidence, theme reports)
talks to a :class:`~app.infrastructure.llm.chat.ChatModel`, so the same prompts and the same
code checks apply whichever provider answers.
"""
