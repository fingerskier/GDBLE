//! Editor-only export integration. iOS terminates an app that uses CoreBluetooth without
//! `NSBluetoothAlwaysUsageDescription` in its Info.plist, so GDBLE adds the key to iOS exports.
//! Both classes extend editor classes, so gdext registers them at the editor init level only;
//! export templates, which have no editor, never register them. Both are `internal`, so they
//! stay out of the Create Node dialog and the class reference: a `GdbleEditorPlugin` node added
//! to a scene would register a second export plugin and add the key twice.

// gdext 0.5.2 expands `#[class(init)]` to `base: base` under the field's span, so clippy
// reports the generated constructor as if it were written here.
#![allow(clippy::redundant_field_names)]

use godot::classes::{
    EditorExportPlatform, EditorExportPlugin, EditorPlugin, Engine, IEditorExportPlugin,
    IEditorPlugin, Node, ProjectSettings, Resource,
};
use godot::prelude::*;

const USAGE_KEY: &str = "NSBluetoothAlwaysUsageDescription";
const USAGE_SETTING: &str = "gdble/ios/bluetooth_usage_description";
const DEFAULT_USAGE: &str = "This app uses Bluetooth to communicate with nearby devices.";
const PRESET_PLIST_OPTION: &str = "application/additional_plist_content";
/// Godot 4.5+ name of `add_ios_plist_content`. It is called by name so the 4.2 bindings never
/// reference it.
const APPLE_EMBEDDED_PLIST_METHOD: &str = "add_apple_embedded_platform_plist_content";

/// Registered with the editor automatically (gdext calls `editor_add_plugin` for every
/// `EditorPlugin` class), so users have nothing to enable.
#[derive(GodotClass)]
#[class(tool, init, internal, base=EditorPlugin)]
pub struct GdbleEditorPlugin {
    base: Base<EditorPlugin>,
    export: Option<Gd<GdbleExportPlugin>>,
}

#[godot_api]
impl IEditorPlugin for GdbleEditorPlugin {
    fn enter_tree(&mut self) {
        let mut settings = ProjectSettings::singleton();
        let default = DEFAULT_USAGE.to_variant();
        if !settings.has_setting(USAGE_SETTING) {
            settings.set_setting(USAGE_SETTING, &default);
        }
        // As GLOBAL_DEF_BASIC does: an unchanged value is not written to project.godot, and the
        // setting is listed without "Advanced Settings".
        settings.set_initial_value(USAGE_SETTING, &default);
        settings.set_as_basic(USAGE_SETTING, true);

        let export = GdbleExportPlugin::new_gd();
        self.base_mut().add_export_plugin(&export);
        self.export = Some(export);
    }

    fn exit_tree(&mut self) {
        if let Some(export) = self.export.take() {
            self.base_mut().remove_export_plugin(&export);
        }
    }
}

/// Adds the Bluetooth usage description to iOS exports whose preset does not already add it.
#[derive(GodotClass)]
#[class(tool, init, internal, base=EditorExportPlugin)]
pub struct GdbleExportPlugin {
    base: Base<EditorExportPlugin>,
}

#[godot_api]
impl IEditorExportPlugin for GdbleExportPlugin {
    fn get_name(&self) -> GString {
        "GDBLE".into()
    }

    fn supports_platform(&self, platform: Option<Gd<EditorExportPlatform>>) -> bool {
        platform.is_some_and(|platform| platform.get_os_name() == "iOS")
    }

    fn export_begin(
        &mut self,
        features: PackedStringArray,
        _is_debug: bool,
        _path: GString,
        _flags: u32,
    ) {
        // Godot calls export_begin on every plugin for every platform, whatever
        // supports_platform says, and Apple embedded exporters (iOS, visionOS) collect plist
        // content from every plugin. The platform's feature tag keeps this iOS-only.
        let is_ios = features.contains("ios");
        let preset_plist = (is_ios && preset_plist_is_exported(godot_version()))
            .then(|| self.base().get_option(PRESET_PLIST_OPTION).to_string());
        if !needs_usage_entry(is_ios, preset_plist.as_deref()) {
            return;
        }

        let description = ProjectSettings::singleton()
            .get_setting_ex(USAGE_SETTING)
            .default_value(&DEFAULT_USAGE.to_variant())
            .done()
            .to_string();
        let entry = usage_entry(&description);
        if self.base().has_method(APPLE_EMBEDDED_PLIST_METHOD) {
            self.base_mut()
                .call(APPLE_EMBEDDED_PLIST_METHOD, &[entry.to_variant()]);
        } else {
            self.base_mut().add_ios_plist_content(&entry);
        }
    }

    // Required by the Godot 4.2 interface. Godot calls them only after begin_customize_* returns
    // true, which this plugin never does.
    fn customize_resource(
        &mut self,
        _resource: Gd<Resource>,
        _path: GString,
    ) -> Option<Gd<Resource>> {
        None
    }

    fn customize_scene(&mut self, _scene: Gd<Node>, _path: GString) -> Option<Gd<Node>> {
        None
    }

    fn get_customization_configuration_hash(&self) -> u64 {
        0
    }
}

/// The running Godot's `(major, minor)`, from `Engine.get_version_info()`; `(0, 0)` if unreadable.
fn godot_version() -> (i64, i64) {
    let info = Engine::singleton().get_version_info();
    let number = |key: &str| {
        info.get(key)
            .and_then(|value| value.try_to::<i64>().ok())
            .unwrap_or(0)
    };
    (number("major"), number("minor"))
}

/// The iOS exporter writes the preset's `application/additional_plist_content` from Godot 4.3.
/// Godot 4.2 has no such option and ignores a value left in export_presets.cfg, so on 4.2 the
/// plugin always injects: skipping because of that value would ship an app without the key.
fn preset_plist_is_exported(godot: (i64, i64)) -> bool {
    godot >= (4, 3)
}

/// `preset_plist` is the preset's additional plist content, or `None` where the exporter
/// ignores it.
fn needs_usage_entry(is_ios: bool, preset_plist: Option<&str>) -> bool {
    is_ios && !preset_plist.is_some_and(has_usage_key)
}

/// Whether `plist` holds a `<key>NSBluetoothAlwaysUsageDescription</key>` element, allowing
/// whitespace inside it. A mention in a `<string>` or an XML comment does not count.
fn has_usage_key(plist: &str) -> bool {
    let text = without_comments(plist);
    text.match_indices("<key>").any(|(start, open)| {
        text[start + open.len()..]
            .trim_start()
            .strip_prefix(USAGE_KEY)
            .is_some_and(|rest| rest.trim_start().starts_with("</key>"))
    })
}

fn without_comments(xml: &str) -> String {
    let mut text = String::with_capacity(xml.len());
    let mut rest = xml;
    while let Some(start) = rest.find("<!--") {
        text.push_str(&rest[..start]);
        let body = &rest[start + "<!--".len()..];
        // An unterminated comment runs to the end.
        let Some(end) = body.find("-->") else {
            return text;
        };
        rest = &body[end + "-->".len()..];
    }
    text.push_str(rest);
    text
}

fn usage_entry(description: &str) -> String {
    format!(
        "<key>{USAGE_KEY}</key><string>{}</string>",
        xml_escape(description)
    )
}

fn xml_escape(text: &str) -> String {
    let mut escaped = String::with_capacity(text.len());
    for character in text.chars() {
        match character {
            '&' => escaped.push_str("&amp;"),
            '<' => escaped.push_str("&lt;"),
            '>' => escaped.push_str("&gt;"),
            '"' => escaped.push_str("&quot;"),
            '\'' => escaped.push_str("&apos;"),
            _ => escaped.push(character),
        }
    }
    escaped
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn usage_entry_escapes_the_description() {
        assert_eq!(
            usage_entry(r#"Find <your> "R&D" kit's sensors"#),
            "<key>NSBluetoothAlwaysUsageDescription</key>\
             <string>Find &lt;your&gt; &quot;R&amp;D&quot; kit&apos;s sensors</string>"
        );
    }

    #[test]
    fn usage_entry_uses_the_default_description_verbatim() {
        assert_eq!(
            usage_entry(DEFAULT_USAGE),
            "<key>NSBluetoothAlwaysUsageDescription</key>\
             <string>This app uses Bluetooth to communicate with nearby devices.</string>"
        );
    }

    #[test]
    fn injects_for_ios_unless_the_exported_preset_has_the_key() {
        let preset = "<key>NSBluetoothAlwaysUsageDescription</key><string>Mine.</string>";
        assert!(needs_usage_entry(true, Some("")));
        assert!(needs_usage_entry(
            true,
            Some("<key>Other</key><string>x</string>")
        ));
        assert!(!needs_usage_entry(true, Some(preset)));
        // Before Godot 4.3 the iOS exporter ignores the preset's plist content.
        assert!(needs_usage_entry(true, None));
    }

    #[test]
    fn only_a_real_key_element_in_the_preset_suppresses_injection() {
        assert!(!needs_usage_entry(
            true,
            Some("<key>\n  NSBluetoothAlwaysUsageDescription </key><string>Mine.</string>")
        ));
        for mention in [
            "<key>Note</key><string>NSBluetoothAlwaysUsageDescription comes from GDBLE</string>",
            "<!-- NSBluetoothAlwaysUsageDescription is added by GDBLE -->",
            "<!-- <key>NSBluetoothAlwaysUsageDescription</key><string>Old.</string> -->",
            "<key>NSBluetoothAlwaysUsageDescriptionOld</key><string>x</string>",
        ] {
            assert!(needs_usage_entry(true, Some(mention)), "{mention}");
        }
    }

    #[test]
    fn preset_plist_is_exported_from_godot_4_3() {
        assert!(!preset_plist_is_exported((4, 2)));
        assert!(preset_plist_is_exported((4, 3)));
        assert!(preset_plist_is_exported((4, 7)));
        assert!(preset_plist_is_exported((5, 0)));
        // An unreadable version counts as 4.2, so the key is still injected.
        assert!(!preset_plist_is_exported((0, 0)));
    }

    #[test]
    fn never_injects_for_other_platforms() {
        assert!(!needs_usage_entry(false, None));
        assert!(!needs_usage_entry(false, Some("")));
    }
}
