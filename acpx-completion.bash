# Tab completion for acpx in a project's shell: tools, accounts and the usual subcommands.
_acpx() {
  local words before=" ${COMP_WORDS[*]:1:COMP_CWORD-1} "
  COMPREPLY=()
  case "$before" in   # a value, or the name of a conversation: file names, from "-o default"
    *' -f '|*' -s '|*' --file '|*' --session '|*' --name '|*' --cwd '|*' --model '|*' --timeout '|*' --format ') return ;;
    *' sessions '[a-z]*) return ;;
    *' sessions ') words='ensure list history watch close prune' ;;
    *' claude'*|*' qwen'*|*' agy'*) words='exec sessions cancel -s -f --no-wait' ;;
    *) # Bash runs what is in these words, so only plain account names get in.
      words="claude qwen agy $(cd /home/dev/.accounts 2>/dev/null && printf '%s\n' claude/*/ qwen/*/ agy/*/ | tr / - \
        | sed 's/-$//' | grep -xE '(claude|qwen|agy)-[A-Za-z0-9][A-Za-z0-9_-]*')
        --approve-reads --approve-all --format --model --timeout --cwd" ;;
  esac
  mapfile -t COMPREPLY < <(compgen -W "$words" -- "$2")
}
complete -o default -F _acpx acpx
# hm-msg has one subcommand.
complete -W ls hm-msg
