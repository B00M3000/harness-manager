# Tab completion for acpx in a project's shell: tools, accounts and the usual subcommands.
_acpx() {
  local words before=" ${COMP_WORDS[*]:1:COMP_CWORD-1} "
  case "$before" in
    *' sessions '*) words='ensure list history watch close prune' ;;
    *' claude'*|*' qwen'*|*' agy'*) words='exec sessions cancel -s -f --no-wait' ;;
    *) # Bash runs what is in these words, so only plain account names get in.
      words="claude qwen agy $(cd /home/dev/.accounts && printf '%s\n' claude/*/ qwen/*/ agy/*/ | tr / - \
        | sed 's/-$//' | grep -xE '(claude|qwen|agy)-[A-Za-z0-9][A-Za-z0-9_-]*')
        --approve-reads --approve-all --format --model --timeout --cwd" ;;
  esac
  mapfile -t COMPREPLY < <(compgen -W "$words" -- "$2")
}
complete -F _acpx acpx
