# Personal agent instructions

- Don't write code comments, and don't rely on existing ones. Read and trace the code itself, and use the connected data sources (tickets, docs, chat) for product context and original intent.
- Keep every change as small as the task allows. If a slightly different requirement would make the change much simpler, investigate it and raise it before building the larger version.
- No hacky fixes or workarounds without my explicit approval. When a fix starts to feel hacky, step back and find the clean solution.
- Frontend changes only: before opening a PR, run the app locally, check the affected UI and take a screenshot. Upload it through my external browser into a "Screenshot validation" section of the PR description with a one-line note on what was checked, and confirm it renders in the saved description.
