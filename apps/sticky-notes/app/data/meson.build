desktop_conf = configuration_data()
desktop_conf.set('app-id', application_id)

desktop_file = i18n.merge_file(
    input: configure_file(
        input: 'io.github.mauragas.sticky-notes.desktop.in.in',
        output: '@BASENAME@',
        configuration: desktop_conf,
    ),
    output: 'io.github.mauragas.sticky-notes.desktop',
    type: 'desktop',
    po_dir: '../po',
    install: true,
    install_dir: join_paths(get_option('datadir'), 'applications'),
)

desktop_utils = find_program('desktop-file-validate', required: false)
if desktop_utils.found()
    test('Validate desktop file', desktop_utils, args: [desktop_file])
endif

appstream_conf = configuration_data()
appstream_conf.set('app-id', application_id)
appstream_conf.set('gettext-package', GETTEXT_PACKAGE)

appstream_file = i18n.merge_file(
    input: configure_file(
        input: 'io.github.mauragas.sticky-notes.appdata.xml.in.in',
        output: '@BASENAME@',
        configuration: appstream_conf,
    ),
    output: 'io.github.mauragas.sticky-notes.appdata.xml',
    po_dir: '../po',
    install: true,
    install_dir: join_paths(get_option('datadir'), 'appdata'),
)

appstreamcli = find_program('appstreamcli', required: false)
if appstreamcli.found()
    test(
        'Validate appstream file',
        appstreamcli,
        args: ['validate', '--no-net', '--explain', appstream_file],
    )
endif

gsettings_conf = configuration_data()
gsettings_conf.set('app-id', application_id)
gsettings_conf.set('gettext-package', GETTEXT_PACKAGE)

gsettings_schema = configure_file(
    input: 'io.github.mauragas.sticky-notes.gschema.xml.in',
    output: 'io.github.mauragas.sticky-notes.gschema.xml',
    configuration: gsettings_conf,
    install: true,
    install_dir: join_paths(get_option('datadir'), 'glib-2.0/schemas'),
)

compile_schemas = find_program('glib-compile-schemas', required: false)

if compile_schemas.found()
    test(
        'Validate schema file',
        compile_schemas,
        args: ['--strict', '--dry-run', meson.current_build_dir()],
    )
endif

subdir('icons')

compile_local_schemas = custom_target(
    'compile_local_schemas',
    input: gsettings_schema,
    output: 'gschemas.compiled',
    command: [compile_schemas, meson.current_build_dir()],
)

pkgdatadir = join_paths(get_option('datadir'), meson.project_name())

subdir('stylus')

data_res = gnome.compile_resources(
    'io.github.mauragas.sticky-notes.data',
    'io.github.mauragas.sticky-notes.data.gresource.xml',
    dependencies: stylus,
    gresource_bundle: true,
    install: true,
    install_dir: pkgdatadir,
)
