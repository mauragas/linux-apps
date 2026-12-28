project(
    'sticky-notes',
    version: '1.0.0',
    meson_version: '>= 0.62.0',
    default_options: ['warning_level=2', 'werror=false'],
)

application_id = 'io.github.mauragas.sticky-notes'
GETTEXT_PACKAGE = application_id

i18n = import('i18n')
gnome = import('gnome')

gjs_dep = dependency('gjs-1.0', version: '>= 1.54.0')
gjs_console = gjs_dep.get_variable(pkgconfig: 'gjs_console')

package_manager = find_program('yarn', '/usr/local/bin/yarn', required: true)

package_manager_args = ['--cwd', meson.project_source_root()]

yarnrc = get_option('yarnrc')

if yarnrc != ''
    package_manager_args += ['--offline', '--use-yarnrc', yarnrc]
endif

package_manager_deps = custom_target(
    'node-package-manager-deps',
    # --frozen-lockfile: never silently rewrite yarn.lock from a build.
    command: [package_manager, 'install', '--frozen-lockfile', package_manager_args],
    output: ['node-package-manager-out'],
)

subdir('data')
subdir('src')
subdir('po')

gnome.post_install(
    glib_compile_schemas: true,
    gtk_update_icon_cache: true,
    update_desktop_database: true,
)
