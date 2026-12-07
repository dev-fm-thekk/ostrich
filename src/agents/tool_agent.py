from tools.screen import (
    open_app,
    close_window,
    minimize_app,
    split_screen,
    activate_window,
)

from tools.system import (
    set_volume,
    set_brightness,
    screen_shot,
    toggle_microphone,
    refresh_screen,
    toggle_mute,
    pause_media,
    play_next,
    play_previous,
    copy,
    paste,
)

import cactus

screen_tools = [open_app, close_window, minimize_app, split_screen, activate_window]
system_tools = [
    set_volume,
    set_brightness,
    screen_shot,
    toggle_microphone,
    toggle_mute,
    refresh_screen,
    pause_media,
    play_next,
    play_previous,
    copy,
    paste,
]

screen_agent = cactus.Cactus(tools=screen_tools, stateless=True)
system_agent = cactus.Cactus(tools=system_tools, stateless=True)

TOOL_REGISTRY = {fn.__name__: fn for fn in [*screen_tools, *system_tools]}

def tool_agent(agent_type, instruction):
    result = None
    if agent_type == "screen":
        result = screen_agent.complete(instruction)

    elif agent_type == "system":
        result = system_agent.complete(instruction)

    else:
        return None, "Unknow agent"

    return result

if __name__ == "__main__":
    result = tool_agent("screen", "switch to chrome window")
    print(result)

    result = tool_agent("system", "increase volume to 30%")
    print(result)