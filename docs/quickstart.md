# Quick start

From nothing to a working agent in about ten minutes. Most of that is one download. You need
Ubuntu 24.04 or 26.04, or Fedora 44 or 45, and a user that can use `sudo`.

**1. Install.** It ends with `hm setup`, which shows what it changes on this machine and asks
first.

```bash
curl -fsSL https://raw.githubusercontent.com/B00M3000/harness-manager/main/install.sh | bash
```

0.3 is a trial version at first, called `v0.3.0`, and this command then still installs 0.2. The one for the trial is in
[Coming from 0.2](migrating.md#1-install-the-trial-version-and-set-up), also if you never had 0.2.

Do you use Docker here already, or `hm` 0.2? Nothing of that changes: `hm` adds a second Docker service
of its own.

**2. Make a project.** It asks a few questions; Enter takes the default.

```bash
hm init
```

**3. Open its workspace** and pick Claude, Qwen, Antigravity or a shell. The first time, a tool
asks you to log in.

```bash
hm window myproject
```

No browser on this machine? Open the address that the tool shows on your own computer, and paste the code back.

- Claude: `c` copies the address.
- Qwen: you need a Qwen subscription or an API key.
- Antigravity: if it waits for a browser, leave it and run `hm run myproject agy login --no-browser`.

`Ctrl-\` and then `c` opens another window. `Ctrl-\` and then `d` leaves, and everything keeps
running, also when your connection drops. `hm window myproject` brings you back.

**4. Add a second account** next to the first one. The name after `@` is up to you.

```bash
hm run --new myproject claude@work
```

**5. Set up Git**, if you did not do it in step 2. It asks for the server, your name and the
repository.

```bash
hm git myproject
```

`git clone`, `git fetch` and `git push` then work in the project.

That is all you need. Press Tab to complete names and options. Three habits help:

- Push your work to Git often.
- Upgrade with `hm update`, never by hand.
- Tell Claude Code to keep your conversations: it deletes those that nobody used for 30 days. [How](cheatsheet.md#long-work).

Next: the [cheat sheet](cheatsheet.md) has every command. The [README](../README.md) explains the
choices, and its Limits section says what `hm` does not protect you from.
