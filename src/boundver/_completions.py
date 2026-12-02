"""Shell completion scripts for the public boundver CLI.

The command and option tables in this module are the completion contract.  All
three scripts are rendered from those tables so adding an option cannot update
one shell while silently leaving another behind.
"""

from typing import Dict, List, Optional, Tuple

from ._utils import SOURCE_MODES


_SOURCE_CHOICES = " ".join(SOURCE_MODES)

_COMMAND_DESCRIPTIONS: Dict[str, str] = {
    "generate": "Generate or update the lockfile",
    "verify": "Check selected facets against the lockfile",
    "review": "Compare facets and impact across a Git range",
    "predict": "Predict routing for hypothetical paths",
    "diff": "Diff two lockfiles",
    "slice": "Show a slice fingerprint",
    "validate-config": "Validate configuration",
    "check-config": "Alias for validate-config",
    "init": "Create a starter JSON config",
    "add": "Add a component",
    "remove": "Remove a component",
    "status": "Show status and drift",
    "compare-deployment": "Compare against an asserted local deployment reference",
    "coverage": "Report declaration coverage gaps",
    "record-derivation": "Record generated-artifact freshness",
    "explain": "Explain changed files",
    "why": "Explain component drift",
    "discover": "Discover tracked manifests",
    "migrate-lock": "Normalize a current lock or require regeneration",
    "completions": "Emit a completion script",
}

_COMMANDS: Tuple[str, ...] = tuple(_COMMAND_DESCRIPTIONS)

# argparse accepts these before the subcommand.  core.main() intentionally
# normalizes --quiet/--verbose when they occur after it as well.
_GLOBAL_OPTIONS: Tuple[str, ...] = (
    "-h",
    "--help",
    "--version",
    "--quiet",
    "--verbose",
)
_POST_COMMAND_GLOBAL_OPTIONS: Tuple[str, ...] = ("--quiet", "--verbose")

# Keep this table in parser order.  Tests compare it with the live argparse
# parser, including argparse's automatic -h/--help action.
_COMMAND_OPTIONS: Dict[str, Tuple[str, ...]] = {
    "generate": (
        "-h", "--help", "--config", "--out", "--source", "--allow-partial",
        "--dry-run", "--components", "--format", "--limit", "--summary",
        "--allow-custom-providers",
        "--inspect-working-tree",
        "--progress", "--timing", "--timeout",
    ),
    "verify": (
        "-h", "--help", "--config", "--lock", "--source", "--components",
        "--changed-from", "--fail-fast", "--facets", "--transitive",
        "--update", "--strict-config-source", "--baseline", "--write-baseline",
        "--update-baseline", "--format", "--allow-custom-providers",
    ),
    "review": (
        "-h", "--help", "--base", "--target", "--plan-version", "--computed-target", "--merge-base", "--config",
        "--lock", "--facets", "--transitive", "--format", "--summary-file",
        "--allow-custom-providers",
    ),
    "predict": ("-h", "--help", "--paths-file", "--config", "--transitive", "--format"),
    "diff": ("-h", "--help", "--format", "--limit", "--summary"),
    "slice": ("-h", "--help", "--lock", "--format"),
    "validate-config": (
        "-h", "--help", "--config", "--source", "--allow-partial",
        "--allow-custom-providers",
    ),
    "check-config": (
        "-h", "--help", "--config", "--source", "--allow-partial",
        "--allow-custom-providers",
    ),
    "init": ("-h", "--help", "--out", "--force", "--discover"),
    "add": (
        "-h", "--help", "--provider", "--paths", "--boundary-path", "--config",
    ),
    "remove": ("-h", "--help", "--config"),
    "status": (
        "-h", "--help", "--config", "--lock", "--source", "--format",
        "--strict", "--allow-custom-providers",
    ),
    "coverage": (
        "-h", "--help", "--config",
        "--component", "--path-prefix", "--limit", "--summary",
        "--source", "--format", "--strict",
    ),
    "compare-deployment": (
        "-h", "--help", "--environment", "--ref", "--config",
        "--reference-config", "--reference-lock", "--source", "--facets",
        "--limit", "--summary", "--format", "--allow-custom-providers",
    ),
    "record-derivation": ("-h", "--help", "--config", "--source"),
    "explain": (
        "-h", "--help", "--config", "--lock", "--base-ref", "--source",
        "--allow-custom-providers",
    ),
    "why": (
        "-h", "--help", "--slice", "--limit", "--summary", "--config", "--lock", "--base-ref", "--source", "--format",
        "--transitive", "--allow-custom-providers",
    ),
    "discover": (
        "-h", "--help", "--format", "--diff-config", "--config", "--exclude",
    ),
    "migrate-lock": (
        "-h", "--help", "--lock", "--dry-run", "--explain", "--config",
        "--source", "--format",
    ),
    "completions": ("-h", "--help", "--shell"),
}

_OPTION_DESCRIPTIONS: Dict[str, str] = {
    "--computed-target": "Recompute immutable target routing evidence",
    "--plan-version": "Select the routing plan schema version",
    "--paths-file": "Read proposed paths from a file or stdin",
    "-h": "Show help",
    "--help": "Show help",
    "--version": "Show version",
    "--quiet": "Reduce output",
    "--verbose": "Extra diagnostics",
    "--config": "Config file",
    "--slice": "Declared slice to explain",
    "--environment": "Asserted environment label",
    "--ref": "Explicit local deployment Git ref",
    "--reference-config": "Reference config file",
    "--reference-lock": "Reference lockfile",
    "--out": "Lockfile output",
    "--source": "Snapshot source",
    "--allow-partial": "Allow intentional null slice facet inputs",
    "--dry-run": "Preview without writing",
    "--components": "Comma-separated component names",
    "--component": "One coverage component (repeatable)",
    "--path-prefix": "Literal coverage path prefix (repeatable)",
    "--limit": "Maximum displayed detail entries",
    "--summary": "Counts without detail listings",
    "--format": "Output format",
    "--summary-file": "Bounded Markdown plan summary",
    "--allow-custom-providers": "Allow external provider modules",
    "--inspect-working-tree": "Also inspect working-tree drift during HEAD generation",
    "--progress": "Bounded local generation progress",
    "--timing": "Local phase and component timing diagnostics",
    "--timeout": "Computation deadline before publication, in seconds",
    "--lock": "Lockfile",
    "--changed-from": "Git base ref",
    "--base": "Review base Git ref",
    "--target": "Review target Git ref",
    "--merge-base": "Use the unique merge base",
    "--fail-fast": "Report only the highest-severity mismatch",
    "--facets": "Comma-separated gate facets",
    "--transitive": "Include transitive downstream consumers",
    "--update": "Regenerate after reporting drift",
    "--strict-config-source": "Refuse stale-config regeneration",
    "--baseline": "Apply reviewed verification debt",
    "--write-baseline": "Create a verification baseline",
    "--update-baseline": "Remove resolved baseline violations",
    "--force": "Overwrite an existing file",
    "--discover": "Auto-discover components",
    "--provider": "Boundary provider",
    "--paths": "Comma-separated boundary paths",
    "--boundary-path": "One repeatable boundary path (commas preserved)",
    "--strict": "Exit non-zero on warnings or drift",
    "--base-ref": "Git base ref",
    "--diff-config": "Compare discovery with configured roots",
    "--exclude": "Exclude a discovery path prefix",
    "--explain": "Explain migration selector changes",
    "--shell": "Target shell",
}

# option -> (argument label, zsh completion action).  An empty action still
# marks the option as taking a value.  Fish uses the same table to add -r.
_OPTION_ARGUMENTS: Dict[str, Tuple[str, str]] = {
    "--slice": ("slice", ""),
    "--environment": ("environment", ""),
    "--ref": ("Git ref", ""),
    "--reference-config": ("file", "_files"),
    "--reference-lock": ("file", "_files"),
    "--config": ("file", "_files"),
    "--out": ("file", "_files"),
    "--source": ("source", f"({_SOURCE_CHOICES})"),
    "--components": ("components", ""),
    "--component": ("component", ""),
    "--path-prefix": ("prefix", ""),
    "--limit": ("count", ""),
    "--timeout": ("seconds", ""),
    "--format": ("format", ""),
    "--summary-file": ("file", "_files"),
    "--lock": ("file", "_files"),
    "--changed-from": ("Git ref", ""),
    "--base": ("Git ref", ""),
    "--target": ("Git ref", ""),
    "--facets": ("facets", ""),
    "--provider": ("provider", ""),
    "--paths": ("paths", ""),
    "--paths-file": ("file", "_files"),
    "--plan-version": ("version", ""),
    "--boundary-path": ("path", "_files"),
    "--base-ref": ("Git ref", ""),
    "--exclude": ("path", "_files -/"),
    "--baseline": ("file", "_files"),
    "--write-baseline": ("file", "_files"),
    "--update-baseline": ("file", "_files"),
    "--shell": ("shell", "(bash zsh fish)"),
}

_OPTION_CHOICES: Dict[str, Tuple[str, ...]] = {
    "--source": SOURCE_MODES,
    "--format": ("json", "text"),
    "--shell": ("bash", "zsh", "fish"),
}

_COMMAND_OPTION_CHOICES: Dict[Tuple[str, str], Tuple[str, ...]] = {
    ("generate", "--format"): ("json", "text", "changes-json"),
    ("diff", "--format"): ("json", "text", "changes-json", "upgrade-json"),
    ("verify", "--format"): ("json", "text", "scoped-json"),
    ("review", "--format"): ("json", "text", "plan"),
    ("review", "--plan-version"): ("1", "2"),
    ("predict", "--format"): ("text", "json"),
}

_FILE_OPTIONS = (
    "--reference-config", "--reference-lock",
    "--config", "--lock", "--out", "--baseline", "--write-baseline", "--paths-file",
    "--update-baseline", "--boundary-path", "--summary-file",
)

# zsh can describe positional arguments without custom parsing functions.
_COMMAND_POSITIONALS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "diff": (("old lock", "_files"), ("new lock", "_files")),
    "review": (("BASE..TARGET", ""),),
    "predict": (("path", "_files"),),
    "slice": (("slice", ""),),
    "add": (("name", ""), ("path", "_files")),
    "remove": (("name", ""),),
    "record-derivation": (("derivation", ""),),
    "explain": (("component", ""),),
    "why": (("component", ""),),
}


def _options_after_command(command: str) -> Tuple[str, ...]:
    """Return every option accepted in post-command position."""
    return _COMMAND_OPTIONS[command] + _POST_COMMAND_GLOBAL_OPTIONS


def _choices_for(command: Optional[str], option: str) -> Optional[Tuple[str, ...]]:
    if command is not None:
        specific = _COMMAND_OPTION_CHOICES.get((command, option))
        if specific is not None:
            return specific
    return _OPTION_CHOICES.get(option)


def _bash_choice_assignment(option: str, indent: str) -> str:
    default = _OPTION_CHOICES.get(option, ())
    overrides = sorted(
        (command, choices)
        for (command, candidate), choices in _COMMAND_OPTION_CHOICES.items()
        if candidate == option
    )
    if not overrides:
        return f'{indent}options="{" ".join(default)}"'
    lines = [f'{indent}case "$command" in']
    for command, choices in overrides:
        lines.append(
            f'{indent}  {command}) options="{" ".join(choices)}" ;;'
        )
    lines.extend(
        (
            f'{indent}  *) options="{" ".join(default)}" ;;',
            f"{indent}esac",
        )
    )
    return "\n".join(lines)


def _render_bash() -> str:
    command_pattern = "|".join(_COMMANDS)
    root_words = " ".join(_COMMANDS + _GLOBAL_OPTIONS)
    value_pattern = "|".join(_OPTION_ARGUMENTS)
    file_options = tuple(
        option
        for option, (_label, action) in _OPTION_ARGUMENTS.items()
        if action == "_files"
    )
    file_pattern = "|".join(file_options)
    file_equals_pattern = "|".join(
        "{0}=*".format(option) for option in file_options
    )
    plain_value_pattern = "|".join(
        option
        for option in _OPTION_ARGUMENTS
        if option not in _OPTION_CHOICES and option not in file_options
    )
    plain_value_equals_pattern = "|".join(
        "{0}=*".format(option)
        for option in _OPTION_ARGUMENTS
        if option not in _OPTION_CHOICES and option not in file_options
    )
    choice_cases = "\n".join(
        "        {0})\n{1}\n            ;;".format(
            option,
            _bash_choice_assignment(option, "            "),
        )
        for option in _OPTION_CHOICES
    )
    choice_equals_cases = "\n".join(
        """        {option}=*)
            option_prefix="${{cur%%=*}}="
            value="${{cur#*=}}"
{choice_assignment}
            COMPREPLY=()
            while IFS= read -r reply; do
                COMPREPLY+=("${{option_prefix}}${{reply}}")
            done < <(compgen -W "{choices}" -- "$value")
            return
            ;;""".format(
            option=option,
            choice_assignment=_bash_choice_assignment(option, "            "),
            choices="${options}",
        )
        for option in _OPTION_CHOICES
    )
    file_position_pattern = "|".join(
        "{0}:{1}".format(command, index)
        for command, positionals in _COMMAND_POSITIONALS.items()
        for index, (_label, action) in enumerate(positionals, start=1)
        if action == "_files"
    )
    plain_position_pattern = "|".join(
        "{0}:{1}".format(command, index)
        for command, positionals in _COMMAND_POSITIONALS.items()
        for index, (_label, action) in enumerate(positionals, start=1)
        if action != "_files"
    )
    cases = "\n".join(
        '        {0}) options="{1}" ;;'.format(
            command, " ".join(_options_after_command(command))
        )
        for command in _COMMANDS
    )
    return """# boundver bash completion
_boundver_completions() {{
    local cur prev command command_index options word reply i
    local option_prefix value
    local expect_value=0 after_double_dash=0 positional_index=0
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    prev="${{COMP_WORDS[COMP_CWORD-1]}}"
    command=""
    command_index=0

    # Global flags may precede the command, so do not assume COMP_WORDS[1].
    for ((i=1; i<COMP_CWORD; i++)); do
        word="${{COMP_WORDS[i]}}"
        case "$word" in
            {command_pattern}) command="$word"; command_index=$i; break ;;
        esac
    done

    # Count completed positional arguments while skipping option values.  This
    # keeps value-taking options from falling back to command-option results.
    if [[ -n "$command" ]]; then
        for ((i=command_index+1; i<COMP_CWORD; i++)); do
            word="${{COMP_WORDS[i]}}"
            if (( after_double_dash )); then
                positional_index=$((positional_index + 1))
                continue
            fi
            if (( expect_value )); then
                expect_value=0
                continue
            fi
            case "$word" in
                --) after_double_dash=1 ;;
                --*=*) ;;
                {value_pattern}) expect_value=1 ;;
                -*) ;;
                *) positional_index=$((positional_index + 1)) ;;
            esac
        done
    fi

    # Complete --option=value without losing the option prefix.
    case "$cur" in
{choice_equals_cases}
        {file_equals_pattern})
            option_prefix="${{cur%%=*}}="
            value="${{cur#*=}}"
            COMPREPLY=()
            while IFS= read -r reply; do
                COMPREPLY+=("${{option_prefix}}${{reply}}")
            done < <(compgen -f -- "$value")
            return
            ;;
        {plain_value_equals_pattern}) COMPREPLY=(); return ;;
    esac

    if (( ! after_double_dash )); then
        case "$prev" in
{choice_cases}
            {file_pattern})
                COMPREPLY=()
                while IFS= read -r reply; do
                    COMPREPLY+=("$reply")
                done < <(compgen -f -- "$cur")
                return
                ;;
            {plain_value_pattern}) COMPREPLY=(); return ;;
        esac
        if [[ -n "${{options:-}}" ]]; then
            COMPREPLY=()
            while IFS= read -r reply; do
                COMPREPLY+=("$reply")
            done < <(compgen -W "$options" -- "$cur")
            return
        fi
    fi

    # Positional grammar comes from the same table as zsh completion.
    if [[ -n "$command" && ( $after_double_dash -eq 1 || "$cur" != -* ) ]]; then
        case "$command:$((positional_index + 1))" in
            {file_position_pattern})
                COMPREPLY=()
                while IFS= read -r reply; do
                    COMPREPLY+=("$reply")
                done < <(compgen -f -- "$cur")
                return
                ;;
            {plain_position_pattern}) COMPREPLY=(); return ;;
            *)
                if (( after_double_dash )) || [[ -n "$cur" ]]; then
                    COMPREPLY=()
                    return
                fi
                ;;
        esac
    fi

    if [[ -z "$command" ]]; then
        options="{root_words}"
    else
        case "$command" in
{cases}
            *) options="" ;;
        esac
    fi
    COMPREPLY=()
    while IFS= read -r reply; do
        COMPREPLY+=("$reply")
    done < <(compgen -W "$options" -- "$cur")
}}
complete -F _boundver_completions boundver
""".format(
        command_pattern=command_pattern,
        root_words=root_words,
        cases=cases,
        value_pattern=value_pattern,
        file_pattern=file_pattern,
        file_equals_pattern=file_equals_pattern,
        plain_value_pattern=plain_value_pattern,
        plain_value_equals_pattern=plain_value_equals_pattern,
        choice_cases=choice_cases,
        choice_equals_cases=choice_equals_cases,
        file_position_pattern=file_position_pattern,
        plain_position_pattern=plain_position_pattern,
    )


def _zsh_option(option: str, command: Optional[str] = None) -> str:
    spec = "{0}[{1}]".format(option, _OPTION_DESCRIPTIONS[option])
    argument = _OPTION_ARGUMENTS.get(option)
    if argument is not None:
        label, action = argument
        choices = _choices_for(command, option)
        if choices is not None:
            action = "({0})".format(" ".join(choices))
        spec += ":{0}:{1}".format(label, action)
    return "'{0}'".format(spec)


def _render_zsh() -> str:
    command_lines = "\n".join(
        "      '{0}:{1}'".format(command, _COMMAND_DESCRIPTIONS[command])
        for command in _COMMANDS
    )
    separator = " " + "\\" + "\n      "
    global_arguments = separator.join(
        _zsh_option(option) for option in _GLOBAL_OPTIONS
    )

    command_cases: List[str] = []
    for command in _COMMANDS:
        specs = [
            _zsh_option(option, command)
            for option in _options_after_command(command)
        ]
        for index, (label, action) in enumerate(
            _COMMAND_POSITIONALS.get(command, ()), start=1
        ):
            specs.append("'{0}:{1}:{2}'".format(index, label, action))
        arguments = (" " + "\\" + "\n              ").join(specs)
        command_cases.append(
            "          {0})\n"
            "            _arguments \\\n"
            "              {1}\n"
            "            ;;".format(command, arguments)
        )

    return """#compdef boundver
_boundver() {{
    local -a commands
    local command word
    commands=(
{command_lines}
    )
    _arguments -C \\
      {global_arguments} \\
      '1:command:->command' \\
      '*::arg:->args'
    case $state in
      command) _describe command commands ;;
      args)
        for word in $words[2,-1]; do
          case $word in
            {command_pattern}) command=$word; break ;;
          esac
        done
        case $command in
{command_cases}
        esac ;;
    esac
}}
_boundver
""".format(
        command_lines=command_lines,
        global_arguments=global_arguments,
        command_pattern="|".join(_COMMANDS),
        command_cases="\n".join(command_cases),
    )


def _fish_option(command: str, option: str) -> str:
    # -h is emitted together with --help as a global completion.
    if option in {"-h", "--help"}:
        return ""
    parts = [
        "complete -c boundver",
        "-n '__fish_seen_subcommand_from {0}'".format(command),
        "-l {0}".format(option[2:]),
    ]
    if option in _OPTION_ARGUMENTS:
        parts.append("-r")
    if option in _FILE_OPTIONS:
        parts.append("-F")
    choices = _choices_for(command, option)
    if choices:
        parts.append("-a '{0}'".format(" ".join(choices)))
    parts.append("-d '{0}'".format(_OPTION_DESCRIPTIONS[option]))
    return " ".join(parts)


def _render_fish() -> str:
    commands = " ".join(_COMMANDS)
    command_lines = [
        "complete -c boundver -f "
        "-n \"not __fish_seen_subcommand_from $__boundver_cmds\" "
        "-a '{0}' -d '{1}'".format(command, _COMMAND_DESCRIPTIONS[command])
        for command in _COMMANDS
    ]
    option_lines = [
        "complete -c boundver -s h -l help -d 'Show help'",
        "complete -c boundver -n \"not __fish_seen_subcommand_from $__boundver_cmds\" "
        "-l version -d 'Show version'",
        "complete -c boundver -l quiet -d 'Reduce output'",
        "complete -c boundver -l verbose -d 'Extra diagnostics'",
    ]
    for command in _COMMANDS:
        for option in _COMMAND_OPTIONS[command]:
            line = _fish_option(command, option)
            if line:
                option_lines.append(line)

    return "\n".join(
        [
            "# boundver fish completion",
            "set -l __boundver_cmds {0}".format(commands),
            *command_lines,
            *option_lines,
            "",
        ]
    )


_BASH_COMPLETION = _render_bash()
_ZSH_COMPLETION = _render_zsh()
_FISH_COMPLETION = _render_fish()

_COMPLETION_SCRIPTS: Dict[str, str] = {
    "bash": _BASH_COMPLETION,
    "zsh": _ZSH_COMPLETION,
    "fish": _FISH_COMPLETION,
}
