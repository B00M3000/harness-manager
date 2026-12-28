# Tab completion for hm in bash. Installed as /usr/share/bash-completion/completions/hm.
_hm() {
  local line="${COMP_LINE:0:COMP_POINT}" cur word cut=''
  cur="${line##*[[:space:]]}"
  COMPREPLY=()
  # Bash replaces only what follows the last @, : or =, so leave out what comes before.
  case "$cur" in *[@:=]*) cut="${cur%"${cur##*[@:=]}"}" ;; esac
  while IFS= read -r word; do
    if [ "$word" = :dirs ]; then
      while IFS= read -r word; do COMPREPLY+=("${word#"$cut"}"); done < <(compgen -d -- "$cur")
      compopt -o filenames 2>/dev/null
    else COMPREPLY+=("${word#"$cut"}"); fi
  done < <("${COMP_WORDS[0]}" __complete "$line" 2>/dev/null)
}
complete -F _hm hm
