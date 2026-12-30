# Editors

An editor that speaks ACP (Agent Client Protocol) can use the tools in a project. It starts
`hm acp`, which passes the messages on, so there is no extra server or port.

1. Log in once in a terminal, with the account you want to use: `hm run app claude`, or
   `hm run --new app claude@work` for a new one.
2. Add this command to the editor's settings:

       hm acp app claude@work

   The words are the project, then `claude`, `qwen` or `agy`, with an account if you want one.

**Zed:** copy the entries you need from [`zed-settings.json`](../zed-settings.json) into your
settings, and put your project's name in place of `myproject`.

- **An editor on another machine:** it can start `ssh HOST hm acp app claude`, if `ssh` works
  without asking for a password, and if the project has the same path on both machines. The editor sends its own path.
  If the paths differ, clone the project to the same path there.
- **Files:** your project has the same path inside and outside, so links to files work. An isolated
  project has its code only inside, so an editor cannot open those files.
- **It says nothing, or stops at once:** run the same command in a terminal. Errors are on stderr;
  stdout has only the messages for the editor.

Tested in CI: that all three tools answer the first ACP message. Not tested: a real editor.
