# Quick start

From nothing to a working agent in about ten minutes. Most of that is the first image
build. You need Ubuntu (24.04 or 26.04) or Fedora (44 or 45), and a user that can use `sudo`.

**1. Install**

```bash
curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
```

**2. Make a project.** It asks a few questions; Enter takes the default.

```bash
hm init
```

**3. Start an agent.** The first time, it asks you to log in.

```bash
hm run myproject claude
```

**4. Add a second account**, next to the first one. The name after `@` is up to you.

```bash
hm run myproject claude@work
```

**5. Get a shell** in the same place the agents work, from the project folder.

```bash
hm enter
```

If you logged in to a Git server in step 2, `git clone`, `git fetch` and `git push` work
there. Otherwise, run `hm auth myproject github` on the machine first.

That is all you need. Four habits help:

- Start `tmux` on the machine before `hm run`, so a dropped SSH connection does not
  cut you off from the agent.
- Push your work to Git often.
- Upgrade with `hm update`, never by hand. It brings what is new into your running projects without a restart.
- Tell Claude Code to keep your conversations: it deletes those that nobody used for 30 days. [How](cheatsheet.md#long-work).

Next: the [cheat sheet](cheatsheet.md) has every command. The [README](../README.md)
explains the choices, and its Limits section says what `hm` does not protect you from.
