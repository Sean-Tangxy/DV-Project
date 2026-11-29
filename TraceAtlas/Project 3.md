# Project 3: Visual Explainability of Agent Harnesses

## Background

Build an interactive visualization tool that opens up the observable orchestration and execution process of an **agent harness**: how it organizes instructions, context, model calls, tool execution, and feedback during a task. Investigate how potentially undesirable code patterns or workflow behaviors emerge and develop through this process. The goal is to help developers **trace and diagnose problems, understand their formation, and identify useful intervention points**. **Choose your own analytical dimensions.**

Use **Codex, Claude Code, WorkBuddy, a DeepSeek-based harness, or another agent harness**. Tasks may include mathematical reasoning, design, image creation, coding, debugging, data analysis, or other activities from your coursework, projects, research, or creative practice. Choose tasks that produce **observable execution records** relevant to your analytical questions. Skills, plugins, their contents and configurations, and usage records are valid materials if reasonably and permissibly accessible.

Export as complete an execution trace as possible, linking requests, resource use, tool calls, code changes, results, and recovery. **Every finding must have supporting data views.** Traces explain observed behavior; they do not by themselves reveal internal decision rules or hidden model reasoning. Mark missing evidence and inferred relationships explicitly.

## Possible analytical directions

Choose one or more questions relevant to your task. The following are optional starting points, not required categories:

- **Excessive defensive coding and overengineering:** Where do additional checks, fallback paths, compatibility branches, or abstraction layers enter the code? Are they justified by requirements, observed failures, or project constraints? How do unsupported assumptions or repeated additions accumulate into unnecessary complexity?
- **Loss of focus and scope drift:** How does the recorded work move away from the original goal or acceptance criteria? Trace how task decomposition, newly accessed context, tool results, or feedback precede unrelated edits, unrequested features, or prolonged attention to peripheral issues.
- **Structural confusion and fragmented responsibilities:** How do code exploration and successive edits relate to duplicated implementations, misplaced functionality, fragmented files, or tangled dependencies? Trace affected modules and their relationships to locate where a structural problem begins and how later actions extend it.
- **Repeated patches and problem masking:** How do diagnosis and repair attempts evolve after failures? Examine whether changes address the underlying problem or add workarounds, suppress errors, or weaken validation, and what evidence supports the eventual result.

Connect **concrete evidence of a code or workflow problem** with the instructions, resource access, tool calls, edits, and feedback that preceded and followed it. Combine traces with code structure, diffs, tests, or artifact versions as needed. For tasks beyond coding, explain how the selected analysis helps you diagnose or improve your agent-assisted work.

## Obtaining data: Codex as a reference

Choose methods according to your analysis; investigate equivalent interfaces when using another agent.

- **Offline:** Read saved sessions from `~/.codex/sessions/` (Windows: `%USERPROFILE%\.codex\sessions\`) or your configured location. Extract recorded messages, calls, and results. Logs may contain patches or code in tool inputs and outputs, but cannot guarantee complete historical file versions. Preserve initial files and runtime snapshots or Git checkpoints if code evolution matters.
- **Runtime:** Write a collector that receives hook JSON on standard input and saves events, timestamps, and any required file snapshots. Configure `PreToolUse` and `PostToolUse` commands in the project's `.codex/config.toml`, review and trust them through `/hooks`, and verify collection with a short run. Hooks have limited coverage and do not automatically save file versions. See the [official hooks guide](https://learn.chatgpt.com/docs/hooks).
- **Scripted runs:** Capture the JSONL stream from `codex exec --json`. This starts a separate run. See [non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode).

Where available, retain session/turn/call IDs, timestamps, tool names, arguments, results, status, file versions, and agent relationships. Document actual fields, units, and gaps.

## Suggested Implementation pipeline

1. **Define dimensions:** Identify a potential code or workflow problem, the users and questions your analysis serves, the criteria for assessing the problem, and the evidence needed.
2. **Research access:** Investigate only the necessary fields and verify that you can obtain them.
3. **Process:** Normalize events, link actions and results to code or artifact changes, and define your algorithms and measures. Mark uncertain links and missing evidence.
4. **Visualize and integrate:** Support tracing from an observed problem to relevant execution events and underlying evidence. Choose how users access the views during their work.
5. **Iterate:** Test with actual tasks and refine the questions, collection, analysis, and interface.

Possible integrations include a hook-fed companion dashboard, a [plugin](https://developers.openai.com/plugins/build/plugins), [MCP tools](https://developers.openai.com/plugins/build/app-quickstart), or a custom client using [Codex App Server](https://learn.chatgpt.com/docs/app-server). Embedded UI depends on host support; select an approach that fits your questions.

## Submission requirements

Submit **a project report and complete project code**.

### Project report

Organize the report into these five parts:

1. **Analysis focus:** Define your topic, main questions, analytical dimensions, and intended audience or users. Describe the potential code or workflow problems you investigate, your criteria for identifying them, and how the analysis helps users diagnose or improve their work.
2. **Data processing and algorithms:** Describe the data used, cleaning and transformation steps, feature or metric definitions, and analytical algorithms. Explain your choices and how you checked the results.
3. **Frontend visualization design:** Explain the interface or narrative structure, visual encodings, interactions, and coordination between views. Show how the design serves your analytical goals.
4. **Findings:** Present your main insights with supporting data views, relevant screenshots, and a clear explanation of how the visual evidence supports each claim. Trace identified problems through relevant execution events and code or artifact changes, and discuss possible intervention points where supported. Distinguish observations from interpretations; findings may also show that a suspected problem is justified or unsupported by the evidence.
5. **Limitations:** Discuss data coverage and quality, assumptions, methodological and design limitations, and the scope of your conclusions.

### Project code

Submit the complete frontend and any backend, data-processing scripts, analytical code, and configuration needed to reproduce the project. Include a README with dependencies, data placement or collection instructions, processing steps, and startup commands. Provide the derived data or generation steps needed to reproduce the reported views and findings.

Follow the course announcement for the deadline, submission platform, and file-format limits.

If you encounter any problems, feel free to contact the TA at [zhuych2026@shanghaitech.edu.cn](mailto:zhuych2026@shanghaitech.edu.cn).
