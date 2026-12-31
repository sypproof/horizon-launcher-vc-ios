#!/usr/bin/env python3
"""Add a touch-friendly chat command for opening the Voice Chat menu on iOS builds."""

from pathlib import Path

path = Path("native-mods-build/voice_chat/src/hooks.rs")
if not path.is_file():
    raise SystemExit(f"Voice Chat source was not generated at {path}")

source = path.read_text(encoding="utf-8")
if '"vcmenu"' in source:
    print("Voice Chat menu command is already present")
    raise SystemExit(0)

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
    raise SystemExit("Voice Chat hooks imports changed; refusing to patch an unexpected source version")

needle = "    fn register_configs(\n"
methods = """    // Touchscreen players have no physical V key. These commands let them open the
    // same clickable menu from the in-game chat: /vc menu or /vcmenu.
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
    raise SystemExit("Could not find register_configs hook; refusing to patch an unexpected source version")
source = source.replace(needle, methods + needle, 1)
path.write_text(source, encoding="utf-8")
print("Added /vc menu and /vcmenu touch-access commands")
