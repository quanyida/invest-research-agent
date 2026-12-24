# REQ-AGENT-011 developer handoff

Implementation: 34ccec56277c0762296323d7ac51be33e8f33b29

- Ordinary chat uses the user-supplied Markdown verbatim. The root prompt document is checked against the runtime constant. Research base prompt was compared with main with and without memory; both match.
- Removed ToolGuidanceMiddleware and the appended tool routing section. Toolkit schemas, optional workflows, time budget and separate ReAct delivery hints remain.
- Verified at the SDK send breakpoint that the base prompt and time section are present, the tool routing section is absent and web/history tool schemas are present. Stopped before transmission.
- Windows local pytest: 71 targeted passed; 883 total passed, 2 skipped, 1 existing warning. No live model or benchmark rerun. No configuration or database changes.
