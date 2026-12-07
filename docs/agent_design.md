# Sequential Agent Design

## Architecture Overview

```mermaid
flowchart TD
    U(["User Query"]) --> O["Orchestrator"]

    O -->|"Structured JSON:<br/>tool_category<br/>tool_resolution_instruction<br/>context_resolution_instruction (optional)<br/>context_function (optional)"| TR["Tool Resolution Node"]

    TR -->|"Resolved Tool Function<br/>(from tool_category + tool_resolution_instruction)"| CR["Context Resolution Stage"]

    subgraph CR ["Context Resolution Stage"]
        direction TB
        CF["Fetch Context<br/>(via context_function)"] --> CRA["context_resolution Agent<br/>(resolved tool + fetched context + context_resolution_instruction)"]
    end

    CR -->|"Resolved Arguments"| EX["Executor Stage"]
    EX -->|"Execute function(arguments)"| ST(["Update State"])
```

## Stage Breakdown

1. **Orchestrator**
   - **Input**: Raw user query.
   - **Output (Structured JSON)**:
     - `tool_category`: Target category of tools to search/use.
     - `tool_resolution_instruction`: Instruction guiding which tool function to select.
     - `context_resolution_instruction`: Instruction for resolving arguments (when additional context is needed).
     - `context_function`: Function to invoke to fetch the required context.

2. **Tool Resolution Node**
   - **Input**: `tool_category` and `tool_resolution_instruction` from the Orchestrator.
   - **Output**: The specific tool function to execute.

3. **Context Resolution Stage**
   - **Context Fetch**: Invokes `context_function` (if needed) to gather runtime context.
   - **`context_resolution` Agent**: Uses the tool function identified in Tool Resolution, the fetched context, and `context_resolution_instruction` to determine the exact function arguments.

4. **Executor Stage**
   - **Input**: Resolved tool function and resolved arguments.
   - **Action**: Executes the function with the arguments and updates the agent state.
