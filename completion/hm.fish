# Tab completion for hm in fish. "hm __complete LINE" knows the words.
function __hm_words
    for word in (hm __complete (commandline -cp | string collect) 2>/dev/null)
        switch $word
            case :dirs
                __fish_complete_directories (commandline -ct)
            case :files
                __fish_complete_path (commandline -ct)
            case '*'
                echo $word
        end
    end
end
complete -c hm -f -a '(__hm_words)'
