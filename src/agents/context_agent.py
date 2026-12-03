from openai import OpenAI
from context.context import list_windows, get_app_aliases

client = OpenAI(
    base_url="http://127.0.0.1:8080/v1",
    api_key="not-needed"
)

system_instruction = f"""You are a context resolution agent. You are a given two things: a context and an instruction.
                    According to the instruction resolute the context."""

def run_context_agent(ctx, instruction):
    res = client.chat.completions.create(
        model="Qwen2.5-1.5B-Instruct",
        messages=[
            {
                "role": "system",
                "content": system_instruction.strip()
            },
            {
                "role": "user",
                "content": f"Context: {ctx} instruction: {instruction}"
            }
        ]
    )

    return res.choices[0].message.content

if __name__ == "__main__":
    """
    windows = list_windows()
    ctx = "".join(list(map(lambda item: f"{item.window_id} {item.name}\n", windows)))
    instruction = "From the above context, find the window id of the opened chrome window"
    res = run_context_agent(ctx, instruction)
    print(res)
    """