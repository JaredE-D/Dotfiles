# Remote hosts usually lack the "alacritty" terminfo entry, which makes tmux
# fail with "missing or unsuitable terminal". Advertise a universally known one.
function ssh --wraps ssh --description 'ssh with a TERM that remote hosts understand'
    if test "$TERM" = alacritty
        TERM=xterm-256color command ssh $argv
    else
        command ssh $argv
    end
end
