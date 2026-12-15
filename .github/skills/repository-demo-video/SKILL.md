---
name: repository-demo-video
description: Record and verify a local demo of the Git Repository local AI and RAG Assistant.
---

# Repository demo video

Record a real, reproducible workflow using the project setup in the
[README](../../../README.md). Use an isolated Compose project and volumes and
either a dedicated synthetic test repository or an isolated, clean copy of a
public repository owned and explicitly approved by the user. Verify that the
copy and anything visible in the recording contain no sensitive content.
For an explicitly requested MCP demo against the running app, use its existing
approved public repository, index and model volumes read-only in a separate,
network-disabled MCP container instead. Do not copy or re-index the repository,
modify the running app, sync sources or rebuild its index during capture.
Use the [MCP showcase runner](../../../docs/videos/mcp-showcase.md) to rehearse
and generate client configuration; keep setup off-camera and show both expanded
MCP tools, source excerpts and citations for "What UI frameworks are used?".
Never record another person's repository, credentials, private source, model
data, or unrelated desktop activity.

1. Agree the scenario and expected result. Rehearse starting the stack, checking
   model readiness, indexing, asking a question, and inspecting retrieved
   source lines. Include relevant loading and error states when they are part
   of the demonstration.
2. Use available browser-recording tools to capture the real interface and
   actions. Do not mask failures or present mockups as application footage.
   Record a repeatable script or exact steps alongside the evidence.
3. Keep the video at most 120 seconds. Review the complete recording,
   including its duration, visible text, transitions and any audio, before
   sharing or publishing. Verify that displayed citations correspond to the
   recorded repository revision; report missing or incorrect citations.
4. Record the application revision, model, scenario, viewport, outcome and any
   limitations. A video does not replace tests or live accessibility checks.
5. Stop and clean up only resources created for this recording. Keep temporary
   files out of the repository and obtain approval before publishing media.
