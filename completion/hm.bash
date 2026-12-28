# Tab completion for hm in bash. "hm __complete LINE" knows the words.
_hm() {
  local line="${COMP_LINE:0:COMP_POINT}" cur word breaks='' cut=''
  cur="${line##*[[:space:]]}"
  COMPREPLY=()
  # Bash replaces only what follows the last : or =, or starts with the last @, so leave out what comes before.
  for word in @ : =; do [[ "$COMP_WORDBREAKS" == *"$word"* ]] && breaks+="$word"; done
  if [[ -n "$breaks" && "$cur" == *["$breaks"]* ]]; then cut="${cur%"${cur##*["$breaks"]}"}" cut="${cut%@}"; fi
  while IFS= read -r word; do
    case "$word" in
      :dirs|:files)
        compopt -o filenames 2>/dev/null
        while IFS= read -r word; do COMPREPLY+=("${word#"$cut"}"); done < <(case "$word" in :dirs) compgen -d -- "$cur" ;; *) compgen -f -- "$cur" ;; esac) ;;
      *=) compopt -o nospace 2>/dev/null; COMPREPLY+=("${word#"$cut"}") ;;   # a value follows
      *) COMPREPLY+=("${word#"$cut"}") ;;
    esac
  done < <("${COMP_WORDS[0]}" __complete "$line" 2>/dev/null)
}
complete -F _hm hm
