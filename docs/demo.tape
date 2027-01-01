# Run from the repository root after generating the fixtures.
# See docs/README.md.
Output docs/demo.gif

Require ffmpeg
Require python3

Set Shell "bash"
Set FontSize 19
Set FontFamily "Inconsolata"
Set Width 1000
Set Height 620
Set Padding 24
Set Framerate 20
Set Theme "Dracula"
Set TypingSpeed 50ms

Hide
Type 'export PATH="$PWD/.venv/bin:$PATH" HOME=/tmp/line-to-gphotos-demo PS1="$ "'
Enter
Type "cd && cd line-to-gphotos && export PS1='$ ' && clear"
Enter
Sleep 500ms
Show

Sleep 800ms
Type "ls -F exports"
Sleep 300ms
Enter
Sleep 3s

Type@35ms 'cat "exports/Camp 2024/_album_title.txt"'
Sleep 300ms
Enter
Sleep 2s

Type "line-to-gphotos --dry-run"
Sleep 300ms
Enter
Sleep 5500ms
