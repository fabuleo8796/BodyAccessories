using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using Il2CppInterop.Runtime;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace BodyAccessories;

/// The rigged Flippy pack (this was the FIH Blender Pack mod, now part of Body Accessories): copies Flippy for the
/// "FIH Flippy Pack" Blender add-on (fih_flippy_pack.py) out of the running game, a little each frame:
///   1. Finds the skin prefabs (Skin_Cover_*, Skin_Face_*, back items, hats) in the asset bundles the game has loaded
///      (or, if none are, opens the game's bundle files one by one and closes them again after).
///   2. Reads each body skin's colour texture, each face's expression sheet and screen colour, back from the GPU (the
///      game's textures and meshes aren't CPU-readable): Graphics.Blit + AsyncGPUReadback, a few at a time.
///   3. Reads one mesh set per body shape (standard, bare, and the special ones) and the screen, also from the GPU.
///   4. Writes pack.json, meshes/*.obj (Blender axes: +Z up the phone, -Y screen), covers/ faces/ screens/ *.png.
/// It runs by itself once, 3 s after the main menu shows up (again after a game update, or with CopyAgain), and from
/// the panel's Copy button. Everything's logged into config\FIHBlenderPack\report.txt (the folder keeps the FIH Blender
/// Pack's name, so the add-on and packs made by the old standalone mod keep working).
internal static class FlippyPack
{
    enum Step { Idle, Scan, FileScan, Read }
    static Step step = Step.Idle;
    internal static bool Busy => step != Step.Idle;

    static StringBuilder report;
    static List<AssetBundle> loaded;
    static List<string> files;
    static readonly List<AssetBundle> owned = new(); // bundles we opened ourselves: closed when done
    static int index;
    // only the async loaders: the sync ones (LoadFromFile, LoadAllAssets) are rebuilt by Il2CppInterop and can crash
    // the game (modding kit trap 19); these are what Addressables call themselves
    static AssetBundleRequest assetsReq;
    static AssetBundleCreateRequest fileReq;
    static AssetBundle current;
    static bool currentOwned;
    static float started;
    static readonly Dictionary<string, GameObject> covers = new(), faces = new(), backs = new();
    static readonly List<string> backJson = new(), hatJson = new();
    static readonly Dictionary<string, GameObject> hats = new();
    static readonly Dictionary<string, Matrix4x4> sockets = new(); // skin category -> where the game attaches it (Flippy's frame)
    static readonly List<TexJob> texQueue = new(), texActive = new();
    static readonly List<MeshJob> meshJobs = new();
    static readonly List<string> coverJson = new(), faceJson = new();
    static readonly Dictionary<string, string> meshFiles = new();
    static Matrix4x4 coverM = Matrix4x4.identity, faceM = Matrix4x4.identity;
    static int texDone, texFailed;

    sealed class TexJob
    {
        public Texture Tex;
        public string File = "";
        public int W, H;
        public RenderTexture Rt;
        public AsyncGPUReadbackRequest Req;
    }

    sealed class MeshJob
    {
        public string Variant = "", Part = "";
        public Mesh Mesh;
        public Matrix4x4 ToRoot;
        public GraphicsBuffer VB, IB;
        public AsyncGPUReadbackRequest VReq, IReq;
        public bool HasV, HasI, Failed;
        public int Stride, Pos = -1, Nrm = -1, Uv = -1, Count;
        public VertexAttributeFormat PosF, NrmF, UvF;
        public byte[] VData, IData;
    }

    static string PackJson => Path.Combine(Plugin.PackFolder, "pack.json");

    /// No pack yet, or one made by another version of the game.
    internal static bool NeedsCopy()
    {
        if (!File.Exists(PackJson)) return true;
        try { return !File.ReadAllText(PackJson).Contains($"\"game\": \"{Esc(Application.version)}\""); }
        catch { return true; }
    }

    /// What the panel shows: the last copy's result, or "" before any.
    internal static string LastStatus = "";
    static Action<bool> whenDone;
    static float menuSince = -1f, nextLook;
    static bool checkedOnce, standaloneChecked;
    /// The old standalone FIH Blender Pack mod is installed too: it copies at the main menu itself, so this doesn't.
    internal static bool Standalone;

    internal static void Start(Action<bool> done = null)
    {
        if (Busy) { if (done != null) whenDone += done; return; }
        whenDone = done;
        assetsReq = null; fileReq = null; current = null;
        report = new StringBuilder($"Body Accessories {Plugin.Version} (rigged Flippy pack): copy from the game {Application.version}, {DateTime.Now:yyyy-MM-dd HH:mm:ss}\n");
        covers.Clear(); faces.Clear(); texQueue.Clear(); texActive.Clear(); meshJobs.Clear(); coverJson.Clear(); faceJson.Clear(); backJson.Clear(); hatJson.Clear(); sockets.Clear(); backs.Clear(); hats.Clear(); meshFiles.Clear(); owned.Clear();
        texDone = texFailed = 0;
        loaded = Resources.FindObjectsOfTypeAll<AssetBundle>().ToList();
        report.AppendLine($"{loaded.Count} asset bundles loaded");
        index = 0;
        started = Time.unscaledTime;
        step = Step.Scan;
        Plugin.Logger.LogInfo("copying Flippy for the Blender pack (skins, faces, shapes)…");
    }

    /// Every frame: the copy's next bit of work, or (once per game start) the automatic copy at the main menu.
    internal static void Tick()
    {
        if (step == Step.Idle) { Auto(); return; }
        try
        {
            switch (step)
            {
                case Step.Scan: ScanLoaded(); break;
                case Step.FileScan: ScanFiles(); break;
                case Step.Read: Read(); break;
            }
        }
        catch (Exception e) { Finish(false, "stopped: " + e.Message); }
    }

    /// Once the main menu has been up for 3 s (the game has loaded its skins by then): copies when there's no pack
    /// yet, the game was updated since, or CopyAgain is on.
    static void Auto()
    {
        if (checkedOnce || Time.unscaledTime < nextLook) return;
        nextLook = Time.unscaledTime + 1f;
        try
        {
            if (!standaloneChecked)
            {
                standaloneChecked = true;
                Standalone = BepInEx.Unity.IL2CPP.IL2CPPChainloader.Instance.Plugins.ContainsKey("com.fabuleo8796.fihblenderpack");
                if (Standalone) Plugin.Logger.LogInfo("the old FIH Blender Pack mod is installed: it copies the rigged Flippy pack (you can remove it, Body Accessories does it now)");
            }
            if (Standalone || (!Plugin.PackAuto.Value && !Plugin.PackCopyAgain.Value)) { checkedOnce = true; return; }
            if (Resources.FindObjectsOfTypeAll<EHS.MainMenu.MainMenuManager>().Length == 0) { menuSince = -1f; return; }
            if (menuSince < 0f) menuSince = Time.unscaledTime;
            if (Time.unscaledTime - menuSince < 3f) return;
            checkedOnce = true;
            if (Plugin.PackCopyAgain.Value || NeedsCopy())
            {
                Plugin.PackCopyAgain.Value = false;
                Start();
            }
            else Plugin.Logger.LogInfo("the rigged Flippy pack is up to date (set [Rigged Flippy] CopyAgain = true to copy it again)");
        }
        catch (Exception e)
        {
            checkedOnce = true;
            Plugin.Logger.LogError("rigged Flippy pack: " + e);
        }
    }

    static string countsFor;
    static string counts = "";

    /// "63 skins, 32 faces, 23 back items, 24 hats" from pack.json (read again only when it changes), or "" with none.
    internal static string Counts()
    {
        try
        {
            if (!File.Exists(PackJson)) return "";
            var key = File.GetLastWriteTimeUtc(PackJson).Ticks.ToString(CultureInfo.InvariantCulture);
            if (key == countsFor) return counts;
            var text = File.ReadAllText(PackJson);
            int Count(string list, string next)
            {
                int a = text.IndexOf($"\"{list}\": [", StringComparison.Ordinal);
                if (a < 0) return 0;
                int b = next != null ? text.IndexOf($"\"{next}\": [", a, StringComparison.Ordinal) : -1;
                if (b < 0) b = text.Length;
                int n = 0;
                for (int i = text.IndexOf("{\"id\": ", a, StringComparison.Ordinal); i >= 0 && i < b; i = text.IndexOf("{\"id\": ", i + 1, StringComparison.Ordinal)) n++;
                return n;
            }
            counts = $"{Count("covers", "faces")} skins, {Count("faces", "backs")} faces, {Count("backs", "hats")} back items, {Count("hats", null)} hats";
            countsFor = key;
            return counts;
        }
        catch { return ""; }
    }

    // ---------------------------------------------------------------- finding the skins

    /// Starts reading a bundle's prefabs; true while that's still going.
    static bool Looking(AssetBundle b, bool ours)
    {
        if (assetsReq == null)
        {
            if (b == null) return false;
            current = b;
            currentOwned = ours;
            assetsReq = b.LoadAllAssetsAsync(Il2CppType.Of<GameObject>());
            return true;
        }
        if (!assetsReq.isDone) return true;
        var req = assetsReq;
        assetsReq = null;
        int found = 0;
        try { found = Collect(current, req.allAssets); }
        catch (Exception e) { report.AppendLine($"bundle '{current.name}': {e.Message}"); }
        if (currentOwned && found == 0)
        {
            // one of ours without skins: close it now, so memory stays low while the others get opened
            owned.Remove(current);
            try { current.Unload(true); } catch { /* best effort */ }
        }
        return false;
    }

    static int Collect(AssetBundle b, Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<Object> all)
    {
        if (all == null) return 0;
        int n = 0;
        foreach (var o in all)
        {
            var go = o?.TryCast<GameObject>();
            if (go == null) continue;
            string name = go.name;
            if (name.StartsWith("Skin_Cover_") && !covers.ContainsKey(name)) { covers[name] = go; n++; }
            else if (name.StartsWith("Skin_Face_") && !faces.ContainsKey(name)) { faces[name] = go; n++; }
            else if (name.StartsWith("Skin_AccessoryBack_") && !name.Contains("Template") && !backs.ContainsKey(name)) { backs[name] = go; n++; }
            else if (name.StartsWith("Skin_AccessoryHead_") && !name.Contains("Template") && !name.EndsWith("_Default") && !hats.ContainsKey(name)) { hats[name] = go; n++; }
        }
        if (n > 0) report.AppendLine($"bundle '{b.name}': {n} skin prefabs");
        return n;
    }

    static void ScanLoaded()
    {
        if (index < loaded.Count)
        {
            bool busy;
            try { busy = Looking(loaded[index], false); }
            catch (Exception e) { report.AppendLine($"bundle {index}: {e.Message}"); assetsReq = null; busy = false; }
            if (!busy) index++;
            return;
        }
        if (covers.Count > 0 && faces.Count > 0) { Plan(); return; }
        // not loaded yet: open the game's bundle files ourselves
        var dir = Path.Combine(Application.streamingAssetsPath, "aa", "StandaloneWindows64");
        files = Directory.Exists(dir) ? Directory.GetFiles(dir, "*.bundle").ToList() : new List<string>();
        report.AppendLine($"no skins in the loaded bundles: opening {files.Count} bundle files");
        index = 0;
        step = Step.FileScan;
    }

    static void ScanFiles()
    {
        if (index < files.Count)
        {
            try
            {
                if (assetsReq != null) { if (!Looking(current, true)) index++; return; }
                if (fileReq == null) { fileReq = AssetBundle.LoadFromFileAsync(files[index]); return; }
                if (!fileReq.isDone) return;
                var b = fileReq.assetBundle; // null when the game already has it open
                fileReq = null;
                if (b == null) { index++; return; }
                owned.Add(b);
                if (!Looking(b, true)) index++;
            }
            catch (Exception e) { report.AppendLine($"{Path.GetFileName(files[index])}: {e.Message}"); fileReq = null; assetsReq = null; index++; }
            return;
        }
        if (covers.Count == 0) { Finish(false, "found no skins in the game's files"); return; }
        Plan();
    }

    // ---------------------------------------------------------------- what to read

    static List<MeshRenderer> Lod0(GameObject go) =>
        go.GetComponentsInChildren<MeshRenderer>(true).Where(r => r != null && !r.gameObject.name.Contains("Outline") && (!r.gameObject.name.Contains("_LOD") || r.gameObject.name.EndsWith("_LOD0"))).ToList();

    /// The full-detail parts of an item: plain meshes and skinned ones (capes, wings), never the black outline shells.
    static List<(Renderer r, Mesh mesh)> Parts(GameObject go)
    {
        var list = new List<(Renderer, Mesh)>();
        foreach (var r in go.GetComponentsInChildren<Renderer>(true))
        {
            if (r == null) continue;
            string n = r.gameObject.name;
            if (n.Contains("Outline") || (n.Contains("_LOD") && !n.EndsWith("_LOD0"))) continue;
            Mesh mesh = null;
            var smr = r.TryCast<SkinnedMeshRenderer>();
            if (smr != null) mesh = smr.sharedMesh;
            else { var mf = r.GetComponent<MeshFilter>(); if (mf != null) mesh = mf.sharedMesh; }
            if (mesh != null) list.Add((r, mesh));
        }
        return list;
    }

    static Texture Tex(Material m, string prop) => m != null && m.HasProperty(prop) ? m.GetTexture(prop) : null;

    static string Variant(List<MeshRenderer> parts)
    {
        foreach (var r in parts)
        {
            var mf = r.GetComponent<MeshFilter>();
            var n = mf != null && mf.sharedMesh != null ? mf.sharedMesh.name : r.gameObject.name;
            if (n.Contains("Player_v5_Bare")) return "bare";
            if (n.Contains("Player_v5")) return "standard";
            var s = n.Replace("SM_", "").Replace("_LOD0", "").Replace("_Front", "").Replace("_Back", "").Replace("_Case", "").Replace("Case", "");
            return new string(s.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
        }
        return "standard";
    }

    static string Nice(string id)
    {
        var sb = new StringBuilder();
        for (int i = 0; i < id.Length; i++)
        {
            char c = id[i];
            if (c == '_') { sb.Append(' '); continue; }
            if (i > 0 && char.IsUpper(c) && (char.IsLower(id[i - 1]) || char.IsDigit(id[i - 1]))) sb.Append(' ');
            sb.Append(c);
        }
        return sb.ToString().Trim();
    }

    static string QueueTex(Texture t, string folder, int max)
    {
        var file = folder + "/" + Safe(t.name) + ".png";
        if (texQueue.Any(j => j.File == file) || texActive.Any(j => j.File == file)) return file;
        float k = Math.Min(1f, (float)max / Math.Max(t.width, t.height));
        texQueue.Add(new TexJob { Tex = t, File = file, W = Math.Max(1, (int)(t.width * k)), H = Math.Max(1, (int)(t.height * k)) });
        return file;
    }

    static string Safe(string s) => new string(s.Select(c => char.IsLetterOrDigit(c) || c == '_' || c == '-' ? c : '_').ToArray());

    static void Plan()
    {
        FindContainers();
        FindSockets();
        var variants = new Dictionary<string, GameObject>();
        foreach (var kv in covers.OrderBy(k => k.Key))
        {
            var parts = Lod0(kv.Value);
            if (parts.Count == 0) continue;
            var tex = Tex(parts[0].sharedMaterial, "_MainTex");
            if (tex == null) { report.AppendLine($"{kv.Key}: no colour texture"); continue; }
            string variant = Variant(parts);
            if (!variants.ContainsKey(variant)) variants[variant] = kv.Value;
            string id = kv.Key.Substring("Skin_Cover_".Length);
            string file = QueueTex(tex, "covers", 2048);
            coverJson.Add($"{{\"id\": \"{Esc(id)}\", \"name\": \"{Esc(Nice(id))}\", \"texture\": \"{file}\", \"mesh\": \"{variant}\"}}");
        }
        GameObject screenFrom = null;
        foreach (var kv in faces.OrderBy(k => k.Key))
        {
            var parts = Lod0(kv.Value);
            if (parts.Count == 0) continue;
            var m = parts[0].sharedMaterial;
            Texture atlas = Tex(m, "_FaceTexture"), screen = Tex(m, "_BaseTexture");
            if (atlas == null || screen == null) continue;
            if (screenFrom == null || kv.Key == "Skin_Face_Default") screenFrom = kv.Value;
            float hue = m.HasProperty("_Hue") ? m.GetFloat("_Hue") : 0f;
            // dark screens: the face's lines glow in this (HDR) colour
            var glow = m.HasProperty("_EmissiveScreenColor") ? m.GetColor("_EmissiveScreenColor") : Color.black;
            string glowJson = glow.r + glow.g + glow.b > 0.01f ? $", \"glow\": [{F(glow.r)}, {F(glow.g)}, {F(glow.b)}]" : "";
            string id = kv.Key.Substring("Skin_Face_".Length);
            faceJson.Add($"{{\"id\": \"{Esc(id)}\", \"name\": \"{Esc(Nice(id))}\", \"atlas\": \"{QueueTex(atlas, "faces", 2048)}\", \"screen\": \"{QueueTex(screen, "screens", 2048)}\", \"hue\": {F(hue)}{glowJson}}}");
        }
        Items(backs, "Skin_AccessoryBack_", "AccessoryBack", "back", backJson);
        Items(hats, "Skin_AccessoryHead_", "AccessoryHead", "hat", hatJson);
        foreach (var kv in variants) Meshes(kv.Key, kv.Value, coverM);
        if (screenFrom != null) Meshes("screen", screenFrom, sockets.TryGetValue("Face", out var fs) ? fs : faceM);
        report.AppendLine($"{coverJson.Count} body skins, {faceJson.Count} faces, {backJson.Count} back items, {hatJson.Count} hats, shapes: {string.Join(", ", variants.Keys)}; {texQueue.Count} textures to read");
        step = Step.Read;
    }

    /// Worn items (back items, hats): each one's parts, put where the game attaches that kind of item. "moves" = the
    /// game animates it (cloth physics or bones), so the add-on gives it bones and the cloth button.
    static void Items(Dictionary<string, GameObject> found, string prefix, string socket, string kindName, List<string> json)
    {
        var place = sockets.TryGetValue(socket, out var sm) ? sm : coverM;
        foreach (var kv in found.OrderBy(k => k.Key))
        {
            string id = kv.Key.Substring(prefix.Length).Replace("Cloth_", "");
            var partsJson = new List<string>();
            var root = kv.Value.transform;
            bool skinned = false;
            foreach (var pr in Parts(kv.Value))
            {
                var r = pr.r;
                skinned |= r.TryCast<SkinnedMeshRenderer>() != null;
                var tex = Tex(r.sharedMaterial, "_MainTex");
                string part = Safe(r.gameObject.name).ToLowerInvariant();
                string texFile = tex != null ? QueueTex(tex, kindName + "s", 2048) : "";
                var j = new MeshJob { Variant = kindName + "_" + Safe(id), Part = part, Mesh = pr.mesh, ToRoot = place * root.worldToLocalMatrix * r.transform.localToWorldMatrix };
                try { Begin(j); } catch (Exception e) { j.Failed = true; report.AppendLine($"{kindName} {id}/{part}: couldn't start: {e.Message}"); }
                meshJobs.Add(j);
                partsJson.Add($"{{\"object\": \"{part}\", \"texture\": \"{texFile}\"}}");
            }
            if (partsJson.Count == 0) continue;
            bool cloth = false;
            foreach (var c in kv.Value.GetComponentsInChildren<Component>(true))
                if (c != null && c.GetIl2CppType().Name.Contains("Magica") && !c.GetIl2CppType().Name.Contains("Collider")) { cloth = true; break; }
            string kind = kindName == "back" ? (kv.Key.Contains("Cape") || kv.Key.Contains("Cloth_") ? "cape" : kv.Key.Contains("Wing") ? "wings" : "item") : "hat";
            bool moves = cloth || skinned || kind == "cape";
            json.Add($"{{\"id\": \"{Esc(id)}\", \"name\": \"{Esc(Nice(id))}\", \"mesh\": \"meshes/{kindName}_{Safe(id)}.obj\", \"kind\": \"{kind}\", \"moves\": {(moves ? "true" : "false")}, \"parts\": [{string.Join(", ", partsJson)}]}}");
        }
    }

    /// Where the game attaches each kind of skin: every SkinPrefabHandler has a category and a socket. Measured from the
    /// Cover's socket, in Flippy's frame (coverM), so every item lines up with the body.
    static void FindSockets()
    {
        try
        {
            var all = Resources.FindObjectsOfTypeAll<EHS.Skins.SkinPrefabHandler>();
            foreach (var h in all)
            {
                if (h == null || h.socket == null || h.category.ToString() != "Cover") continue;
                var baseT = h.socket;
                var root = baseT.root;
                sockets.Clear();
                foreach (var o in all)
                {
                    if (o == null || o.socket == null || o.socket.root.Pointer != root.Pointer) continue;
                    string cat = o.category.ToString();
                    if (sockets.ContainsKey(cat)) continue;
                    sockets[cat] = coverM * baseT.worldToLocalMatrix * o.socket.localToWorldMatrix;
                    report.AppendLine($"socket {cat}: '{o.socket.name}' at {sockets[cat].GetColumn(3)}");
                }
                if (sockets.ContainsKey("AccessoryBack")) return;
            }
        }
        catch (Exception e) { report.AppendLine("couldn't read the skin sockets: " + e.Message); }
        if (sockets.Count == 0) report.AppendLine("no skin sockets found: back items sit on the body's origin");
    }

    /// Where the game puts the Cover and the Face on Flippy (found on a Flippy in the scene; identity if none is there).
    static void FindContainers()
    {
        try
        {
            foreach (var vh in Resources.FindObjectsOfTypeAll<EHS.PlayerVisualsHandler>())
            {
                var visual = vh != null ? vh.playerVisualT : null;
                if (visual == null) continue;
                var c = visual.Find("Visuals_Regular/Cover");
                var f = visual.Find("Visuals_Always/Face");
                if (c == null || f == null) continue;
                coverM = visual.worldToLocalMatrix * c.localToWorldMatrix;
                faceM = visual.worldToLocalMatrix * f.localToWorldMatrix;
                report.AppendLine($"Cover/Face places from '{visual.name}': cover at {coverM.GetColumn(3)}, face at {faceM.GetColumn(3)}");
                return;
            }
        }
        catch (Exception e) { report.AppendLine("couldn't find a Flippy to measure: " + e.Message); }
        report.AppendLine("no Flippy in the scene: Cover and Face at the origin");
    }

    static void Meshes(string variant, GameObject prefab, Matrix4x4 container)
    {
        var root = prefab.transform;
        foreach (var r in Lod0(prefab))
        {
            var mf = r.GetComponent<MeshFilter>();
            if (mf == null || mf.sharedMesh == null) continue;
            string n = r.gameObject.name;
            string part = variant == "screen" ? "screen" : n.Contains("Front") ? "front" : n.Contains("Back") ? "back" : Safe(n).ToLowerInvariant();
            var j = new MeshJob { Variant = variant, Part = part, Mesh = mf.sharedMesh, ToRoot = container * root.worldToLocalMatrix * r.transform.localToWorldMatrix };
            try { Begin(j); }
            catch (Exception e) { j.Failed = true; report.AppendLine($"{variant}/{part}: couldn't start: {e.Message}"); }
            meshJobs.Add(j);
        }
    }

    static void Begin(MeshJob j)
    {
        var m = j.Mesh;
        j.Count = m.vertexCount;
        int stream = -1;
        foreach (var a in m.GetVertexAttributes())
        {
            int off = m.GetVertexAttributeOffset(a.attribute);
            if (a.attribute == VertexAttribute.Position) { j.Pos = off; j.PosF = a.format; stream = a.stream; }
            else if (a.attribute == VertexAttribute.Normal && j.Nrm < 0 && a.stream == Math.Max(0, stream)) { j.Nrm = off; j.NrmF = a.format; }
            else if (a.attribute == VertexAttribute.TexCoord0 && a.stream == Math.Max(0, stream)) { j.Uv = off; j.UvF = a.format; }
        }
        if (stream < 0) throw new Exception("no positions");
        j.Stride = m.GetVertexBufferStride(stream);
        // read only: never change the mesh's buffer targets (that wipes the game's non-readable meshes, kit trap)
        j.VB = m.GetVertexBuffer(stream);
        j.IB = m.GetIndexBuffer();
        if (j.VB == null || j.IB == null) throw new Exception("the GPU buffers aren't available");
        j.VReq = AsyncGPUReadback.Request(j.VB);
        j.IReq = AsyncGPUReadback.Request(j.IB);
        report.AppendLine($"{j.Variant}/{j.Part}: mesh '{m.name}', {m.vertexCount} vertices");
    }

    // ---------------------------------------------------------------- reading back

    static void Read()
    {
        // textures: 4 at a time (each one is a GPU copy of up to 2048 x 2048)
        while (texActive.Count < 4 && texQueue.Count > 0)
        {
            var j = texQueue[0];
            texQueue.RemoveAt(0);
            try
            {
                j.Rt = RenderTexture.GetTemporary(j.W, j.H, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
                Graphics.Blit(j.Tex, j.Rt);
                j.Req = AsyncGPUReadback.Request(j.Rt, 0, TextureFormat.RGBA32);
                texActive.Add(j);
            }
            catch (Exception e) { texFailed++; report.AppendLine($"{j.File}: {e.Message}"); }
        }
        foreach (var j in texActive.ToList())
        {
            if (!j.Req.done) continue;
            texActive.Remove(j);
            try
            {
                if (j.Req.hasError) throw new Exception("readback error");
                var path = Path.Combine(Plugin.PackFolder, j.File.Replace('/', Path.DirectorySeparatorChar));
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                File.WriteAllBytes(path, Png(Bytes(j.Req), j.W, j.H));
                texDone++;
            }
            catch (Exception e) { texFailed++; report.AppendLine($"{j.File}: {e.Message}"); }
            finally { RenderTexture.ReleaseTemporary(j.Rt); }
        }
        bool meshesWaiting = false;
        foreach (var j in meshJobs)
        {
            if (j.Failed) continue;
            try
            {
                if (!j.HasV && j.VReq.done) { if (j.VReq.hasError) throw new Exception("vertex readback error"); j.VData = Bytes(j.VReq); j.HasV = true; }
                if (!j.HasI && j.IReq.done) { if (j.IReq.hasError) throw new Exception("index readback error"); j.IData = Bytes(j.IReq); j.HasI = true; }
                if (!j.HasV || !j.HasI) meshesWaiting = true;
            }
            catch (Exception e) { j.Failed = true; report.AppendLine($"{j.Variant}/{j.Part}: {e.Message}"); }
        }
        if ((texQueue.Count > 0 || texActive.Count > 0 || meshesWaiting) && Time.unscaledTime - started < 180f) return;
        Write();
    }

    static unsafe byte[] Bytes(AsyncGPUReadbackRequest r)
    {
        int size = r.layerDataSize;
        var ptr = r.GetDataRaw(0);
        var b = new byte[size];
        System.Runtime.InteropServices.Marshal.Copy(ptr, b, 0, size);
        return b;
    }

    // ---------------------------------------------------------------- writing

    static void Write()
    {
        Directory.CreateDirectory(Path.Combine(Plugin.PackFolder, "meshes"));
        var inv = CultureInfo.InvariantCulture;
        foreach (var group in meshJobs.Where(j => !j.Failed && j.VData != null && j.IData != null).GroupBy(j => j.Variant))
        {
            var obj = new StringBuilder($"# Flippy's '{group.Key}' shape, copied from your game by Body Accessories (Blender axes: +Z up the phone, -Y screen)\n");
            int baseV = 1;
            var lo = new Vector3 { x = float.MaxValue, y = float.MaxValue, z = float.MaxValue };
            var hi = new Vector3 { x = float.MinValue, y = float.MinValue, z = float.MinValue };
            foreach (var j in group)
            {
                obj.AppendLine($"o {j.Part}");
                for (int v = 0; v < j.Count; v++)
                {
                    var p = j.ToRoot.MultiplyPoint3x4(Read3(j.VData, v * j.Stride + j.Pos, j.PosF));
                    lo = Vector3.Min(lo, p); hi = Vector3.Max(hi, p);
                    obj.Append("v ").Append(p.x.ToString("0.#####", inv)).Append(' ').Append((-p.y).ToString("0.#####", inv)).Append(' ').Append(p.z.ToString("0.#####", inv)).Append('\n');
                }
                bool uv = j.Uv >= 0, nrm = j.Nrm >= 0;
                if (uv)
                    for (int v = 0; v < j.Count; v++)
                    {
                        var t = Read2(j.VData, v * j.Stride + j.Uv, j.UvF);
                        obj.Append("vt ").Append(t.x.ToString("0.#####", inv)).Append(' ').Append(t.y.ToString("0.#####", inv)).Append('\n');
                    }
                if (nrm)
                    for (int v = 0; v < j.Count; v++)
                    {
                        var n = j.ToRoot.MultiplyVector(Read3(j.VData, v * j.Stride + j.Nrm, j.NrmF)).normalized;
                        obj.Append("vn ").Append(n.x.ToString("0.####", inv)).Append(' ').Append((-n.y).ToString("0.####", inv)).Append(' ').Append(n.z.ToString("0.####", inv)).Append('\n');
                    }
                bool wide = j.IB.stride == 4;
                int n3 = j.IData.Length / (wide ? 4 : 2) / 3 * 3;
                for (int i = 0; i < n3; i += 3)
                {
                    int a = Index(j.IData, i, wide), b = Index(j.IData, i + 1, wide), c = Index(j.IData, i + 2, wide);
                    // Unity's clockwise -> Blender's counter-clockwise (the y flip mirrors, so two corners swap)
                    obj.Append("f ").Append(Corner(a + baseV, uv, nrm)).Append(' ').Append(Corner(c + baseV, uv, nrm)).Append(' ').Append(Corner(b + baseV, uv, nrm)).Append('\n');
                }
                baseV += j.Count;
            }
            var rel = $"meshes/{group.Key}.obj";
            File.WriteAllText(Path.Combine(Plugin.PackFolder, "meshes", group.Key + ".obj"), obj.ToString());
            meshFiles[group.Key] = rel;
            report.AppendLine($"{rel}: {group.Count()} part(s), from {lo} to {hi} (game axes)");
        }
        if (!meshFiles.ContainsKey("standard") || !meshFiles.ContainsKey("screen")) { Finish(false, "couldn't read Flippy's standard shape or his screen"); return; }
        var json = new StringBuilder("{\n");
        json.AppendLine("  \"version\": 1,");
        json.AppendLine($"  \"game\": \"{Esc(Application.version)}\",");
        json.AppendLine($"  \"made_by\": \"Body Accessories {Plugin.Version}\",");
        json.AppendLine("  \"meshes\": {" + string.Join(", ", meshFiles.Where(kv => !kv.Key.StartsWith("back_") && !kv.Key.StartsWith("hat_")).Select(kv => $"\"{kv.Key}\": \"{kv.Value}\"")) + "},");
        json.AppendLine("  \"covers\": [\n    " + string.Join(",\n    ", coverJson) + "\n  ],");
        json.AppendLine("  \"faces\": [\n    " + string.Join(",\n    ", faceJson) + "\n  ],");
        json.AppendLine("  \"backs\": [\n    " + string.Join(",\n    ", backJson.Where(b => meshFiles.ContainsKey("back_" + Safe(Between(b, "\"id\": \"", "\""))))) + "\n  ],");
        json.AppendLine("  \"hats\": [\n    " + string.Join(",\n    ", hatJson.Where(b => meshFiles.ContainsKey("hat_" + Safe(Between(b, "\"id\": \"", "\""))))) + "\n  ]");
        json.AppendLine("}");
        File.WriteAllText(PackJson + ".tmp", json.ToString());
        if (File.Exists(PackJson)) File.Delete(PackJson);
        File.Move(PackJson + ".tmp", PackJson);
        Finish(true, $"{coverJson.Count} body skins, {faceJson.Count} faces, {backJson.Count} back items, {hatJson.Count} hats, {meshFiles.Count - 1} shape(s), {texDone} textures ({texFailed} failed)");
    }

    /// The mod is being switched off mid-copy: close the game files we opened (a half copy is redone next time).
    internal static void Abort()
    {
        if (step == Step.Idle) return;
        whenDone = null;
        Finish(false, "stopped: the mod was switched off");
    }

    static void Finish(bool ok, string status)
    {
        report?.AppendLine((ok ? "OK: " : "FAILED: ") + status);
        try
        {
            Directory.CreateDirectory(Plugin.PackFolder);
            File.WriteAllText(Path.Combine(Plugin.PackFolder, "report.txt"), report?.ToString() ?? status);
        }
        catch { /* only the report */ }
        foreach (var j in meshJobs)
            try { j.VB?.Release(); j.IB?.Release(); } catch { /* best effort */ }
        foreach (var j in texActive)
            try { RenderTexture.ReleaseTemporary(j.Rt); } catch { /* best effort */ }
        foreach (var b in owned)
            try { b.Unload(true); } catch { /* best effort */ }
        owned.Clear();
        covers.Clear(); faces.Clear(); backs.Clear(); hats.Clear(); meshJobs.Clear(); texActive.Clear(); texQueue.Clear();
        step = Step.Idle;
        LastStatus = ok ? "" : status;
        var done = whenDone;
        whenDone = null;
        try { done?.Invoke(ok); } catch (Exception e) { Plugin.Logger.LogWarning("after the pack copy: " + e.Message); }
        if (ok) Plugin.Logger.LogInfo($"Blender pack ready: {status} in {Plugin.PackFolder}");
        else Plugin.Logger.LogWarning($"Blender pack: {status} (details in {Path.Combine(Plugin.PackFolder, "report.txt")})");
    }

    static string Between(string s, string a, string b)
    {
        int i = s.IndexOf(a, StringComparison.Ordinal);
        if (i < 0) return "";
        i += a.Length;
        int j = s.IndexOf(b, i, StringComparison.Ordinal);
        return j < 0 ? "" : s.Substring(i, j - i);
    }

    static string F(float v) => v.ToString("0.###", CultureInfo.InvariantCulture);

    static string Esc(string s) => (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"");

    static string Corner(int i, bool uv, bool nrm) => uv && nrm ? $"{i}/{i}/{i}" : uv ? $"{i}/{i}" : nrm ? $"{i}//{i}" : $"{i}";

    static int Index(byte[] d, int i, bool wide) => wide ? (int)BitConverter.ToUInt32(d, i * 4) : BitConverter.ToUInt16(d, i * 2);

    static float Comp(byte[] d, int o, VertexAttributeFormat f, int k) => f switch
    {
        VertexAttributeFormat.Float32 => BitConverter.ToSingle(d, o + k * 4),
        VertexAttributeFormat.Float16 => (float)BitConverter.Int16BitsToHalf(BitConverter.ToInt16(d, o + k * 2)),
        VertexAttributeFormat.SNorm16 => Math.Max(-1f, BitConverter.ToInt16(d, o + k * 2) / 32767f),
        VertexAttributeFormat.UNorm16 => BitConverter.ToUInt16(d, o + k * 2) / 65535f,
        VertexAttributeFormat.SNorm8 => Math.Max(-1f, (sbyte)d[o + k] / 127f),
        VertexAttributeFormat.UNorm8 => d[o + k] / 255f,
        _ => 0f,
    };

    static Vector3 Read3(byte[] d, int o, VertexAttributeFormat f) => new() { x = Comp(d, o, f, 0), y = Comp(d, o, f, 1), z = Comp(d, o, f, 2) };
    static Vector2 Read2(byte[] d, int o, VertexAttributeFormat f) => new() { x = Comp(d, o, f, 0), y = Comp(d, o, f, 1) };

    /// RGBA rows from the GPU (bottom row first) to a PNG (top row first).
    static byte[] Png(byte[] rgba, int w, int h)
    {
        using var raw = new MemoryStream();
        using (var z = new ZLibStream(raw, System.IO.Compression.CompressionLevel.Optimal, true))
            for (int y = h - 1; y >= 0; y--)
            {
                z.WriteByte(0);
                z.Write(rgba, y * w * 4, w * 4);
            }
        using var png = new MemoryStream();
        png.Write(new byte[] { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A });
        var ihdr = new byte[13];
        Be(ihdr, 0, w); Be(ihdr, 4, h); ihdr[8] = 8; ihdr[9] = 6;
        Chunk(png, "IHDR", ihdr);
        Chunk(png, "IDAT", raw.ToArray());
        Chunk(png, "IEND", Array.Empty<byte>());
        return png.ToArray();
    }

    static void Be(byte[] b, int o, int v) { b[o] = (byte)(v >> 24); b[o + 1] = (byte)(v >> 16); b[o + 2] = (byte)(v >> 8); b[o + 3] = (byte)v; }

    static void Chunk(Stream s, string type, byte[] data)
    {
        var len = new byte[4]; Be(len, 0, data.Length);
        s.Write(len);
        var t = Encoding.ASCII.GetBytes(type);
        s.Write(t);
        s.Write(data);
        var crc = new byte[4]; Be(crc, 0, (int)Crc(t, data));
        s.Write(crc);
    }

    static uint[] crcTable;

    static uint Crc(byte[] a, byte[] b)
    {
        if (crcTable == null)
        {
            crcTable = new uint[256];
            for (uint n = 0; n < 256; n++) { uint c = n; for (int k = 0; k < 8; k++) c = (c & 1) != 0 ? 0xEDB88320u ^ (c >> 1) : c >> 1; crcTable[n] = c; }
        }
        uint crc = 0xFFFFFFFF;
        foreach (var x in a) crc = crcTable[(crc ^ x) & 0xFF] ^ (crc >> 8);
        foreach (var x in b) crc = crcTable[(crc ^ x) & 0xFF] ^ (crc >> 8);
        return crc ^ 0xFFFFFFFF;
    }
}
