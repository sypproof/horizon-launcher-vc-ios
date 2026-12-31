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


# Decode the full duration carried by an Opus packet. A fixed 960-sample
# destination silently turns any longer valid packet into silence. Preserve
# the mixer's 20 ms frame contract by splitting decoded PCM in the worker.
opus = Path("native-mods-build/voice_chat/src/engine/opus.rs")
worker = Path("native-mods-build/voice_chat/src/engine/net/worker.rs")
if not opus.is_file() or not worker.is_file():
    raise SystemExit("Voice Chat Opus/network source package is incomplete")

source = opus.read_text(encoding="utf-8")
if "MAX_PACKET_FRAME: usize = 5760" not in source:
    source = source.replace(
        "pub const FRAME: usize = 960;\n",
        "pub const FRAME: usize = 960;\n"
        "/// Maximum Opus packet duration: 120 ms at 48 kHz.\n"
        "const MAX_PACKET_FRAME: usize = 5760;\n",
        1,
    )
    source = source.replace(
        "pub struct Decoder {\n    inner: OpusDecoder,\n    out: Vec<f32>,\n}",
        "pub struct Decoder {\n"
        "    inner: OpusDecoder,\n"
        "    out: Vec<f32>,\n"
        "    decode_errors: u32,\n"
        "}",
        1,
    )
    source = source.replace(
        "            out: vec![0.0; FRAME],\n",
        "            out: vec![0.0; MAX_PACKET_FRAME],\n"
        "            decode_errors: 0,\n",
        1,
    )
    old_decode = """    pub fn decode(&mut self, packet: Option<&[u8]>, fec: bool) -> Vec<i16> {
        let decoded = match packet {
            None => self.inner.decode(&[], FRAME, &mut self.out),
            Some(p) if fec => self.inner.decode_fec(p, FRAME, &mut self.out),
            Some(p) => self.inner.decode(p, FRAME, &mut self.out),
        };
        let n = decoded.unwrap_or(0);
        let mut pcm: Vec<i16> = self.out[..n]
            .iter()
            .map(|s| (s * 32768.0).clamp(-32768.0, 32767.0) as i16)
            .collect();
        pcm.resize(FRAME, 0);
        pcm
    }"""
    new_decode = """    pub fn decode(&mut self, packet: Option<&[u8]>, fec: bool) -> Vec<i16> {
        // A normal packet can contain up to 120 ms. PLC and FEC must instead
        // be asked for the exact missing 20 ms frame.
        let frame_size = if packet.is_some() && !fec {
            MAX_PACKET_FRAME
        } else {
            FRAME
        };
        let decoded = match packet {
            None => self.inner.decode(&[], frame_size, &mut self.out),
            Some(p) if fec => self.inner.decode_fec(p, frame_size, &mut self.out),
            Some(p) => self.inner.decode(p, frame_size, &mut self.out),
        };
        let n = match decoded {
            Ok(n) => n,
            Err(error) => {
                if self.decode_errors < 5 {
                    eprintln!("voice_chat: Opus packet decode failed: {error}");
                }
                self.decode_errors = self.decode_errors.saturating_add(1);
                self.reset();
                0
            }
        };
        let mut pcm: Vec<i16> = self.out[..n]
            .iter()
            .map(|s| (s * 32768.0).clamp(-32768.0, 32767.0) as i16)
            .collect();
        if pcm.is_empty() {
            pcm.resize(FRAME, 0);
        }
        pcm
    }"""
    if old_decode not in source:
        raise SystemExit("Opus Decoder::decode changed; refusing an unexpected source version")
    source = source.replace(old_decode, new_decode, 1)
if "mod ios_playback_regressions" not in source:
    source += "\n\n#[cfg(test)]\nmod ios_playback_regressions {\n    use super::*;\n    // Generated by reference libopus 1.5: 48 kHz mono, 20 ms, VOIP, 440 Hz sine.\n    const LIBOPUS_VOIP_PACKET: &[u8] = &[0xf8, 0xb4, 0xf0, 0x05, 0xf4, 0xa1, 0xb8, 0x30, 0xe7, 0xc5, 0x16, 0xb9, 0x74, 0xec, 0xfd, 0xd7, 0xd8, 0x7f, 0x76, 0xc0, 0x56, 0x86, 0xc4, 0x1f, 0x06, 0x55, 0xb5, 0x93, 0x8e, 0xd4, 0x9f, 0xb6, 0x59, 0x00, 0x75, 0x50, 0x8b, 0x0b, 0x18, 0x4c, 0x61, 0xa2, 0x4c, 0x52, 0xae, 0x00, 0xfd, 0xbe, 0x11, 0xb7, 0xf7, 0xdc, 0x7c, 0xe8, 0x9e, 0x73, 0x8d, 0x2d, 0xec, 0x97, 0x64, 0xb5, 0x98, 0x5e, 0x5e, 0x72, 0xbb, 0x1c, 0xd5, 0xfd, 0x45, 0x35, 0xaa, 0xc4, 0xdf, 0x27, 0xf8, 0x27, 0x33, 0xbc, 0xbd, 0xfc, 0x5f, 0x7e, 0x31, 0xa7, 0x6c, 0x06, 0xd1, 0x1b, 0xc6, 0x93, 0xc1, 0x8b, 0xc4, 0x6f, 0xcb, 0xa8, 0x72, 0xc6, 0xfb, 0xe1, 0x90, 0x67, 0xf8, 0x28, 0x87, 0x3e, 0x8a, 0x53, 0xd6, 0x48, 0x87, 0x3e, 0x89, 0xf9, 0x57, 0xaa, 0x44, 0xab, 0x38, 0xa1, 0xbd, 0x91, 0xd4, 0xa8, 0xb7, 0xe4, 0xf7, 0xac, 0x1e, 0x07, 0x99, 0x37, 0x8b, 0x09, 0x75, 0xaa, 0x8b, 0xa6, 0xa3, 0x31, 0x69, 0x55, 0xd2, 0xb4, 0xa7, 0x48, 0x95, 0x39, 0x6b, 0x85, 0x24, 0xeb, 0x90, 0xe7, 0xbe, 0xa6, 0x1c, 0xb1, 0x84, 0x25, 0x35, 0x10, 0x0d, 0xab, 0x72, 0x40, 0xf4, 0x72, 0x2f, 0x06, 0xfe, 0xcf, 0xb1, 0x61, 0xfc, 0x8b, 0x06, 0x90, 0xf1, 0x14, 0x68, 0xec, 0x47, 0xed, 0xae, 0x37, 0x0b, 0x7a, 0x2a, 0xd9, 0xe2, 0x21, 0xb5, 0xe9, 0x35, 0x10, 0x9f, 0x6d];\n    #[test]\n    fn decodes_a_reference_libopus_voice_packet_to_audible_pcm() {\n        let mut decoder = Decoder::new().unwrap();\n        let pcm = decoder.decode(Some(LIBOPUS_VOIP_PACKET), false);\n        assert_eq!(pcm.len(), FRAME);\n        let peak = pcm.iter().map(|sample| sample.unsigned_abs()).max().unwrap();\n        assert!(peak > 1000, \"reference Opus packet decoded too quietly: peak {peak}\");\n    }\n    #[test]\n    fn decodes_a_40ms_opus_packet_without_truncating_it() {\n        let mut encoder = OpusEncoder::new(SAMPLE_RATE as i32, 1, Application::Voip).unwrap();\n        let samples: Vec<i16> = (0..FRAME * 2)\n            .map(|i| ((i as f32 * 440.0 * std::f32::consts::TAU / SAMPLE_RATE as f32).sin() * 9000.0) as i16)\n            .collect();\n        let mut packet = vec![0u8; 1275];\n        let n = encoder.encode_i16(&samples, FRAME * 2, &mut packet).unwrap();\n        let mut decoder = Decoder::new().unwrap();\n        let pcm = decoder.decode(Some(&packet[..n]), false);\n        assert_eq!(pcm.len(), FRAME * 2);\n        assert!(pcm.iter().any(|sample| sample.unsigned_abs() > 1000));\n    }\n}\n"
opus.write_text(source, encoding="utf-8")
print("Patched full-packet Opus decoding and added libopus/40 ms regression tests")

source = worker.read_text(encoding="utf-8")
if "fn append_decoded_frames(" not in source:
    helper = """fn append_decoded_frames(frames: &mut Vec<Vec<i16>>, pcm: Vec<i16>) {
    if pcm.is_empty() {
        frames.push(vec![0; FRAME]);
        return;
    }
    for chunk in pcm.chunks(FRAME) {
        let mut frame = chunk.to_vec();
        frame.resize(FRAME, 0);
        frames.push(frame);
    }
}

"""
    needle = "fn play_with_buffer(\n"
    if needle not in source:
        raise SystemExit("Could not find play_with_buffer; refusing an unexpected source version")
    source = source.replace(needle, helper + needle, 1)
    old_lost = """            frames.push(if i == lost - 1 {
                ch.decoder.decode(Some(&s.data), true)
            } else {
                ch.decoder.decode(None, false)
            });"""
    new_lost = """            append_decoded_frames(
                &mut frames,
                if i == lost - 1 {
                    ch.decoder.decode(Some(&s.data), true)
                } else {
                    ch.decoder.decode(None, false)
                },
            );"""
    if old_lost not in source:
        raise SystemExit("Could not find the packet-loss decode path")
    source = source.replace(old_lost, new_lost, 1)
    old_current = "        frames.push(ch.decoder.decode(Some(&s.data), false));"
    new_current = "        append_decoded_frames(&mut frames, ch.decoder.decode(Some(&s.data), false));"
    if old_current not in source:
        raise SystemExit("Could not find the current-packet decode path")
    source = source.replace(old_current, new_current, 1)
    worker.write_text(source, encoding="utf-8")
    print("Split decoded Opus packets into complete 20 ms mixer frames")
else:
    print("Decoded Opus frame splitting already present")

# The server only sends entity voice packets to eligible nearby listeners.
# If Horizon has not exposed that sender's player entity in this tick's entity
# snapshot, do not silently discard the voice: play it centered until a position
# is available. When a position exists, retain normal distance/panning rules.
source = worker.read_text(encoding="utf-8")
if "fn entity_gains(" not in source:
    helper = """fn entity_gains(
    mode: SpatialMode,
    listener: &crate::mix::Listener,
    at: Option<[f64; 3]>,
    distance: f32,
) -> Option<[f32; 2]> {
    match at {
        Some(at) => spatial_gains(mode, listener, at, distance),
        // The server has already decided this listener should receive the packet.
        // Missing client entity metadata must not turn valid voice into silence.
        None => Some([1.0, 1.0]),
    }
}

"""
    needle = "fn play_with_buffer(\n"
    if needle not in source:
        raise SystemExit("Could not find play_with_buffer for entity-audio fallback")
    source = source.replace(needle, helper + needle, 1)
    old = """        SoundKind::Entity { distance, .. } => {
            let at = shared.players.lock().unwrap().get(&s.sender).copied();
            at.and_then(|at| spatial_gains(mode, &listener, at, distance))
        }"""
    new = """        SoundKind::Entity { distance, .. } => {
            let at = shared.players.lock().unwrap().get(&s.sender).copied();
            entity_gains(mode, &listener, at, distance)
        }"""
    if old not in source:
        raise SystemExit("Could not find entity spatial-gain branch")
    source = source.replace(old, new, 1)
if "mod ios_entity_audio_fallback_tests" not in source:
    source += """

#[cfg(test)]
mod ios_entity_audio_fallback_tests {
    use super::*;

    #[test]
    fn missing_player_entity_metadata_does_not_drop_server_voice() {
        let listener = crate::mix::Listener::default();
        assert_eq!(
            entity_gains(SpatialMode::Normal, &listener, None, 48.0),
            Some([1.0, 1.0])
        );
    }

    #[test]
    fn known_player_positions_still_obey_spatial_distance() {
        let listener = crate::mix::Listener::default();
        assert!(entity_gains(
            SpatialMode::Normal,
            &listener,
            Some([10.0, 0.0, 0.0]),
            48.0
        ).is_some());
        assert_eq!(
            entity_gains(
                SpatialMode::Normal,
                &listener,
                Some([100.0, 0.0, 0.0]),
                48.0
            ),
            None
        );
    }
}
"""
worker.write_text(source, encoding="utf-8")
print("Added a tested non-spatial fallback for server-approved entity voice with missing player metadata")




# The catalog packaging step names the mod from Cargo's package ID. Keep the
# declared config file and the save path aligned with that ID so settings
# actually persist under the file Horizon creates.
config = Path("native-mods-build/voice_chat/src/config.rs")
source = config.read_text(encoding="utf-8")
old_file = 'const FILE: &str = "voice_chat-client.toml";'
new_file = 'const FILE: &str = concat!(env!("CARGO_PKG_NAME"), "-client.toml");'
if old_file in source:
    source = source.replace(old_file, new_file, 1)
elif new_file not in source:
    raise SystemExit("Voice Chat config filename declaration changed unexpectedly")
config.write_text(source, encoding="utf-8")
print("Aligned Voice Chat config declaration/save path with the packaged mod ID")

# Upstream tests used Text::plain(), which this Horizon fork intentionally does
# not expose: Text components remain structured and unresolved. Test fallbacks.
tests = Path("native-mods-build/voice_chat/src/engine/tests.rs")
source = tests.read_text(encoding="utf-8")
source = source.replace(
    '    assert_eq!(invited.plain(), "Успешно пригласили Alex");',
    '''    let TextContent::Translatable { fallback: Some(fallback), .. } = &invited.content else {
        panic!("expected a localized invitation-success fallback");
    };
    assert_eq!(fallback, "Успешно пригласили %s");''',
    1,
)
source = source.replace(
    '''    assert_eq!(
        invite.plain(),
        "Alex пригласил вас в группу Builders. ПРИНЯТЬ"
    );''',
    '''    let TextContent::Translatable { fallback: Some(fallback), .. } = &invite.content else {
        panic!("expected an invitation translation with a localized fallback");
    };
    assert_eq!(fallback, "%s пригласил вас в группу %s. %s");''',
    1,
)
source = source.replace(
    '    assert_eq!(tip.plain(), "Нажмите, чтобы принять приглашение");',
    '''    let TextContent::Translatable { fallback: Some(fallback), .. } = &tip.content else {
        panic!("expected a localized hover fallback");
    };
    assert_eq!(fallback, "Нажмите, чтобы принять приглашение");''',
    1,
)
if ".plain()" in source:
    raise SystemExit("Text::plain() compatibility patch did not replace every call")
tests.write_text(source, encoding="utf-8")
print("Adapted upstream text tests to Horizon's structured Text fallback API")
