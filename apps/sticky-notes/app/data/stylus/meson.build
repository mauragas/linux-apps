stylus_sources = [
    'style.styl',
    'style-selector.styl',
    'style-dark.styl',
    'theme-selector.styl',
]

stylus_outputs = []
foreach source : stylus_sources
    stylus_outputs += source.replace('.styl', '.css')
endforeach

# Partials imported by the entry points: tracked as inputs so editing one
# rebuilds the CSS, but only the entry points are passed to the compiler.
stylus_partials = [
    'colors.styl',
    'util.styl',
    'notes.styl',
    'notes-dark.styl',
    'notes-common.styl',
    'window-common.styl',
]

stylus_entry_args = []
foreach source : stylus_sources
    stylus_entry_args += meson.current_source_dir() / source
endforeach

stylus = custom_target(
    'stylus-compile',
    input: stylus_sources + stylus_partials,
    build_by_default: true,
    command: [
        package_manager,
        package_manager_args,
        'run',
        'css',
        '--out',
        meson.project_build_root() / '@OUTDIR@',
        '--cwd',
        meson.project_build_root(),
        stylus_entry_args,
    ],
    depends: package_manager_deps,
    output: stylus_outputs,
)
