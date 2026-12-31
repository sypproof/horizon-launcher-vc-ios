#!/usr/bin/env python3
"""Patch iOS Voice Chat: touch menu access and the AVAudioSession speaker route."""

from pathlib import Path

hooks = Path("native-mods-build/voice_chat/src/hooks.rs")
voice = Path("native-mods-build/voice_chat/src/engine/voice.rs")
if not hooks.is_file() or not voice.is_file():
    raise SystemExit("Voice Chat source package was not generated at native-mods-build/voice_chat")

# Touchscreen players have no physical V key.
source = hooks.read_text(encoding="utf-8")
if '"vcmenu"' not in source:
    old_imports = [
        """    ClientHost, ConfigKind, Corner, DrawContext, Flow, Hooks, Identifier, KeyRegistration,
    Registrar, RegistrationContext, ServerboundPlayPacket,
""",
        """    ClientHost, ConfigKind, Corner, DrawContext, Flow, GuiDraw, Hooks, Identifier, KeyRegistration,
    Registrar, RegistrationContext, ServerboundPlayPacket,
""",
    ]
    new_import = """    ClientHost, Command, CommandEvent, ConfigKind, Corner, DrawContext, Flow, Hooks, Identifier,
    KeyRegistration, Registrar, RegisterClientCommandsEvent, RegistrationContext,
    ServerboundPlayPacket,
"""
    for old_import in old_imports:
        if old_import in source:
            source = source.replace(old_import, new_import, 1)
            break
    else:
        raise SystemExit("Voice Chat hooks imports changed; refusing an unexpected source version")

    needle = "    fn register_configs(\n"
    methods = """    // Touchscreen players have no physical V key. These commands open the same menu.
    fn register_client_commands(
        &self,
        _: &mut dyn ClientHost,
        event: &mut RegisterClientCommandsEvent<'_>,
    ) {
        event.commands.extend([Command::new("vc menu"), Command::new("vcmenu")]);
    }

    fn command(&self, host: &mut dyn ClientHost, event: &mut CommandEvent<'_>) -> Flow {
        if !matches!(event.command.trim(), "vc menu" | "vcmenu") {
            return Flow::Continue;
        }
        vc::menu_open(None);
        if !host.mod_screen_open(vc::ID) {
            vc::menu_sync(false);
        }
        Flow::Cancel
    }

"""
    if needle not in source:
        raise SystemExit("Could not find register_configs hook; refusing an unexpected source version")
    source = source.replace(needle, methods + needle, 1)
    hooks.write_text(source, encoding="utf-8")
    print("Added /vc menu and /vcmenu touch-access commands")
else:
    print("Touch-access commands already present")

# CPAL opens the output before the input. On iOS the input stream can switch
# AVAudioSession to PlayAndRecord, whose default route is the receiver. Acquire
# Horizon's session first so DefaultToSpeaker is active before either CPAL stream.
source = voice.read_text(encoding="utf-8")
if "ios_audio_session: bool" not in source:
    field = "    pub(super) speaker_test: Option<Instant>,\n}"
    replacement = """    pub(super) speaker_test: Option<Instant>,
    #[cfg(target_os = "ios")]
    ios_audio_session: bool,
}"""
    if field not in source:
        raise SystemExit("Voice state fields changed; refusing to patch an unexpected source version")
    source = source.replace(field, replacement, 1)

    init = "            speaker_test: None,\n"
    init_replacement = """            speaker_test: None,
            #[cfg(target_os = "ios")]
            ios_audio_session: false,
"""
    if init not in source:
        raise SystemExit("Voice state initializer changed; refusing to patch an unexpected source version")
    source = source.replace(init, init_replacement, 1)

    method_needle = "    pub(super) fn restart_audio(&mut self) {\n"
    methods = """    #[cfg(target_os = "ios")]
    fn start_ios_audio_session(&mut self) {
        if self.ios_audio_session {
            return;
        }
        match horizon_gamecontroller::voice::begin_recording(
            horizon_gamecontroller::voice::Choice::Automatic,
        ) {
            Ok(()) => self.ios_audio_session = true,
            Err(error) => eprintln!("voice_chat: iOS audio session: {error}"),
        }
    }

    #[cfg(target_os = "ios")]
    fn stop_ios_audio_session(&mut self) {
        if self.ios_audio_session {
            horizon_gamecontroller::voice::end_recording();
            self.ios_audio_session = false;
        }
    }

"""
    if method_needle not in source:
        raise SystemExit("Could not find restart_audio; refusing an unexpected source version")
    source = source.replace(method_needle, methods + method_needle, 1)

    disabled = """            if let Some(session) = &mut self.session {
                session.audio = None;
            }
            self.mic.clear();
"""
    disabled_replacement = """            if let Some(session) = &mut self.session {
                session.audio = None;
            }
            #[cfg(target_os = "ios")]
            self.stop_ios_audio_session();
            self.mic.clear();
"""
    if disabled not in source:
        raise SystemExit("Could not find the disabled-audio branch")
    source = source.replace(disabled, disabled_replacement, 1)

    active = """        let Some(session) = &mut self.session else {
            return;
        };
"""
    active_replacement = """        if self.session.is_none() {
            return;
        }
        #[cfg(target_os = "ios")]
        self.start_ios_audio_session();
        let Some(session) = &mut self.session else {
            return;
        };
"""
    if active not in source:
        raise SystemExit("Could not find the active audio-session branch")
    source = source.replace(active, active_replacement, 1)

    leave = """        self.stop_audio_tests();
        self.shared.connection.fetch_add(1, Ordering::Relaxed);
        self.session = None;
"""
    leave_replacement = """        self.stop_audio_tests();
        self.shared.connection.fetch_add(1, Ordering::Relaxed);
        self.session = None;
        #[cfg(target_os = "ios")]
        self.stop_ios_audio_session();
"""
    if leave not in source:
        raise SystemExit("Could not find the voice leave path")
    source = source.replace(leave, leave_replacement, 1)
    voice.write_text(source, encoding="utf-8")
    print("Added iOS PlayAndRecord + DefaultToSpeaker lifecycle for Voice Chat")
else:
    print("iOS audio-session integration already present")
