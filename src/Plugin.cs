using System.IO;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using Il2CppInterop.Runtime.Injection;
using UnityEngine;
using UnityEngine.InputSystem;
using Object = UnityEngine.Object;

namespace BodyAccessories;

/// Body Accessories for Flipping is Hard: model anything around Flippy in Blender and wear it in game.
/// X opens the panel: your accessories (wear each or not, Edit opens one in Blender, New starts one), the look, and the
/// Flippy model. Blender opens on a template with the real plain Flippy, copied from your own game. Its "Export to
/// FIH" button (or just saving) writes a .glb into BepInEx\config\BodyAccessories\accessories, and the game puts it
/// on Flippy within a second. Shift+X: accessories on/off.
/// Animations and video textures loop like Blender's timeline. With FIH Sync installed, other modded players see them.
/// Also the rigged Flippy (this was the FIH Blender Pack): at the main menu it copies every skin, face, hat and back
/// item out of your game once, and the panel's Rigged Flippy button opens Blender with him, built by fih_flippy_pack.py.
[BepInPlugin(Guid, "Body Accessories(+)", Version)]
[BepInDependency("com.fabuleo8796.fihsync", BepInDependency.DependencyFlags.SoftDependency)]
public class Plugin : BasePlugin
{
    public const string Guid = "com.fabuleo8796.bodyaccessories", Version = "0.3.1";
    internal static ManualLogSource Logger;
    internal static string Folder;
    internal static ConfigEntry<Key> OpenKey;
    internal static ConfigEntry<bool> Enabled, Outline, PackAuto, PackCopyAgain;
    internal static ConfigEntry<string> BlenderPath, AccessoryName, Hidden;
    internal static ConfigEntry<int> Look;

    public override void Load()
    {
        Logger = Log;
        Folder = Path.GetDirectoryName(typeof(Plugin).Assembly.Location);
        if (string.IsNullOrEmpty(Folder)) Folder = Path.Combine(Paths.PluginPath, "BodyAccessories");
        OpenKey = Config.Bind("Keys", "Panel", Key.X, "Opens the Body Accessories panel. Shift + this key: accessories on/off.");
        Hidden = Config.Bind("Accessories", "Hidden", "", "Accessories you turned off in the panel (names, separated by |).");
        Enabled = Config.Bind("Accessories", "On", true, "Wear the accessories.");
        AccessoryName = Config.Bind("Accessories", "Name", "my_accessory", "The accessory X opens in Blender (its .blend and .glb are named after it).");
        Outline = Config.Bind("Accessories", "ToonOutline", false, "Draw the game's toon outline around accessories (test).");
        Look = Config.Bind("Accessories", "Look", 0, "0 = the game's own player shading, 1 = Unity lit, 2 = flat colour.");
        PackAuto = Config.Bind("Rigged Flippy", "CopyAtMainMenu", true, "Copy every skin, face, hat and back item for the rigged Flippy in Blender, once, at the main menu (and again after a game update). false = only when you press Copy in the panel.");
        PackCopyAgain = Config.Bind("Rigged Flippy", "CopyAgain", false, "true = copy the rigged Flippy pack again the next time you reach the main menu (it turns itself off after).");
        BlenderPath = Config.Bind("Blender", "Path", "", "blender.exe. Empty = find it (Program Files\\Blender Foundation, Steam).");

        ClassInjector.RegisterTypeInIl2Cpp<WearDriver>();
        host = new GameObject("BodyAccessories");
        Object.DontDestroyOnLoad(host);
        host.hideFlags = HideFlags.HideAndDontSave;
        host.AddComponent<WearDriver>();
        Log.LogInfo($"Body Accessories(+) {Version} loaded: {OpenKey.Value} opens Blender, accessories load from {AccessoryFolder}");
    }

    static GameObject host;

    /// FIH Mods Menu can switch the mod off without restarting: accessories come off everyone, the panel goes.
    /// A Blender window it opened stays open (your work is in it).
    public override bool Unload()
    {
        void Try(System.Action a, string what) { try { a(); } catch (System.Exception e) { Log.LogWarning($"switch off ({what}): {e.Message}"); } }
        Try(() => WearDriver.Instance?.Shutdown(), "accessories");
        Try(FlippyPack.Abort, "rigged Flippy copy");
        Try(BlenderGet.Cancel, "Blender download");
        Try(Panel.Shutdown, "panel");
        GameControls.ReleaseNow();
        Try(SyncLink.Stop, "FIH Sync");
        Try(Ui.Shutdown, "toast");
        if (host != null) { host.SetActive(false); Object.Destroy(host); }
        host = null;
        WearDriver.Instance = null;
        Log.LogInfo("Body Accessories(+) switched off");
        return true;
    }

    internal static string DataFolder => Path.Combine(Paths.ConfigPath, "BodyAccessories");
    internal static string ConfigFolder => DataFolder;
    internal static string AccessoryFolder => Path.Combine(DataFolder, "accessories");
    /// The rigged Flippy pack: keeps the FIH Blender Pack's folder name, so the Blender add-on finds it by itself.
    internal static string PackFolder => Path.Combine(Paths.ConfigPath, "FIHBlenderPack");
    internal static string RigFolder => Path.Combine(DataFolder, "rigged");
}
