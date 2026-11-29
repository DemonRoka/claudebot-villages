using System;
using System.Globalization;
using System.IO;
using System.Text;
using Vintagestory.API.Client;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.API.Util;
using Vintagestory.GameContent;
using PanelItems = ClaudeBot.PanelItems;   // one class for players and bots (PanelItems.cs, same mod since 0.3.0)

namespace AdminLink
{
    /// <summary>
    /// Server-only link to the admin panel (admin/admin_panel.py).
    ///  - Every 2 seconds writes &lt;dataPath&gt;/admin-players.json: position, vitals, skin, inventories (each item
    ///    with the game's own tip, PanelItems.Info) and local temperature of online players, plus the game calendar
    ///    (date, speed of time, moon) and the season and temperatures of the year at the spawn; since 1.7 the players'
    ///    own mounts (medallion) with where they are, for the panel's map.
    ///  - Once per start writes admin-itemdefs.json: shape, textures and GUI transform of every item and block,
    ///    so the panel can draw inventory icons.
    ///  - Writes admin-worldconfig.json: every world setting the loaded mods define (Russian names, values,
    ///    defaults, presets), the values the world started with and the current ones, plus server settings.
    ///  - Executes commands the panel drops into admin-cmd.txt (one tab-separated line: id, verb, args) and
    ///    answers in admin-cmd-result.txt. Verbs: ping, exec (console command), move (item between two slots
    ///    of one player), wcset (world settings), scset (server setting), selftest.
    ///  - Applies settings the panel queued in admin-settings-pending.txt while the server was down.
    /// JSON is assembled by hand: the in-game compiler lacks references that Newtonsoft's JArray needs.
    /// </summary>
    public class AdminLinkSystem : ModSystem
    {
        const string Version = "1.7.0";
        static readonly string[] Inventories = { "hotbar", "backpack", "character", "craftinggrid", "mouse" };

        ICoreServerAPI sapi;
        string outPath, tmpPath, cmdPath, resPath;
        int failedInRow;            // writes of the players' file failed in a row
        string settingsDefs, activeValues, settingsSig;   // admin-worldconfig.json parts

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            outPath = Path.Combine(GamePaths.DataPath, "admin-players.json");
            tmpPath = outPath + ".tmp";
            cmdPath = Path.Combine(GamePaths.DataPath, "admin-cmd.txt");
            resPath = Path.Combine(GamePaths.DataPath, "admin-cmd-result.txt");
            // A command written while the server was down must not run now.
            try { File.Delete(cmdPath); File.Delete(resPath); } catch { }
            api.Event.RegisterGameTickListener(ClaudeBot.TickWatch.Watched("adminlink state", Tick), 2000);
            api.Event.RegisterGameTickListener(ClaudeBot.TickWatch.Watched("adminlink command", PollCommand), 100);
            api.Event.ServerRunPhase(EnumServerRunPhase.Shutdown, () => { try { File.Delete(outPath); } catch { } });
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, () =>
            {
                // The values the world runs with from now on: changes made later apply after a restart.
                Safe(new StringBuilder(), t => { activeValues = ValuesJson(); settingsDefs = DefsJson(); });
                WriteSettings(true);
            });
            api.Logger.Notification("[AdminLink] " + Version + ", writing " + outPath);
        }

        // Textures and GUI transforms are freed on a dedicated server once the type packets are built,
        // so the definitions are dumped here, right after all assets are finalized.
        public override void AssetsFinalize(ICoreAPI api)
        {
            if (api.Side != EnumAppSide.Server) return;
            sapi = (ICoreServerAPI)api;
            DumpItemDefs();
        }

        // ---- JSON helpers ----

        static string N(double v) => v.ToString("0.###", CultureInfo.InvariantCulture);
        static string N1(double v) => v.ToString("0.#", CultureInfo.InvariantCulture);

        static string S(string s)
        {
            var sb = new StringBuilder("\"");
            foreach (char c in s ?? "")
            {
                if (c == '"' || c == '\\') sb.Append('\\').Append(c);
                else if (c < ' ') sb.Append("\\u").Append(((int)c).ToString("x4"));
                else sb.Append(c);
            }
            return sb.Append('"').ToString();
        }

        /// <summary>Appends what f writes only if f did not throw, so a broken value cannot corrupt the file.</summary>
        static void Safe(StringBuilder sb, Action<StringBuilder> f)
        {
            var t = new StringBuilder();
            try { f(t); sb.Append(t); } catch { }
        }

        static void Str(StringBuilder sb, string key, string value)
        {
            if (value != null) sb.Append(",\"").Append(key).Append("\":").Append(S(value));
        }

        static void StrArr(StringBuilder sb, string key, string[] arr)
        {
            if (arr == null || arr.Length == 0) return;
            sb.Append(",\"").Append(key).Append("\":[");
            for (int i = 0; i < arr.Length; i++)
            {
                if (i > 0) sb.Append(',');
                sb.Append(S(arr[i]));
            }
            sb.Append(']');
        }

        static void Vec(StringBuilder sb, string key, FastVec3f v)
        {
            sb.Append(",\"").Append(key).Append("\":[").Append(N(v.X)).Append(',').Append(N(v.Y)).Append(',').Append(N(v.Z)).Append(']');
        }

        static void ShapeJson(StringBuilder sb, string key, CompositeShape sh)
        {
            if (sh == null || sh.Base == null) return;
            sb.Append(",\"").Append(key).Append("\":{\"b\":").Append(S(sh.Base.ToString()));
            sb.Append(",\"r\":[").Append(N(sh.rotateX)).Append(',').Append(N(sh.rotateY)).Append(',').Append(N(sh.rotateZ)).Append(']');
            sb.Append(",\"s\":").Append(N(sh.Scale));
            if (sh.VoxelizeTexture) sb.Append(",\"vox\":true");
            if (sh.Overlays != null && sh.Overlays.Length > 0)
            {
                sb.Append(",\"ov\":[");
                for (int i = 0; i < sh.Overlays.Length; i++)
                {
                    if (i > 0) sb.Append(',');
                    sb.Append(S(sh.Overlays[i] == null || sh.Overlays[i].Base == null ? "" : sh.Overlays[i].Base.ToString()));
                }
                sb.Append(']');
            }
            sb.Append('}');
        }

        // The in-game compiler cannot see Dictionary<,> in API signatures (CS0012: the API is built against a
        // newer System.Collections), so texture maps are read through reflection and the non-generic IEnumerable.
        static object Member(object o, string name)
        {
            Type t = o.GetType();
            System.Reflection.FieldInfo f = t.GetField(name);
            if (f != null) return f.GetValue(o);
            System.Reflection.PropertyInfo p = t.GetProperty(name);
            return p == null ? null : p.GetValue(o, null);
        }

        static void TexJson(StringBuilder sb, string key, object owner, string member)
        {
            System.Collections.IEnumerable tex = Member(owner, member) as System.Collections.IEnumerable;
            if (tex == null) return;
            bool first = true;
            foreach (object kv in tex)
            {
                if (kv == null) continue;
                CompositeTexture ct = Member(kv, "Value") as CompositeTexture;
                if (ct == null || ct.Base == null) continue;
                sb.Append(first ? ",\"" + key + "\":{" : ",");
                first = false;
                sb.Append(S(Member(kv, "Key") as string)).Append(':').Append(S(ct.Base.ToString()));
            }
            if (!first) sb.Append('}');
        }

        // ---- item/block definitions for icon rendering in the panel (written once per start) ----

        /// <summary>
        /// What the panel needs to draw a wearable the way the game does: worn items are attached to the
        /// wearer's body shape (step-parented), and their icon is that same body with everything else invisible.
        /// </summary>
        static void WearJson(StringBuilder sb, CollectibleObject c)
        {
            bool wear = c.GetType().Name.Contains("Wearable");
            if (c.CollectibleBehaviors != null)
            {
                foreach (CollectibleBehavior bh in c.CollectibleBehaviors)
                {
                    if (bh is CollectibleBehaviorWearableAttachment) wear = true;
                }
            }
            if (wear) sb.Append(",\"wear\":true");
            JsonObject a = c.Attributes;
            if (a != null && a.Exists)
            {
                Safe(sb, t => Str(t, "cat", a["clothescategory"].AsString(null)));
                Safe(sb, t => Str(t, "winv", a["wearableInvShape"].AsString(null)));
                Safe(sb, t => { if (a["attachShape"].Exists) Str(t, "ash", a["attachShape"]["base"].AsString(null)); });
                Safe(sb, t => Str(t, "wec", a["wearerEntityCode"].AsString(null)));
                Safe(sb, t => { if (a.IsTrue("renderOntoSkin")) t.Append(",\"ros\":true"); });
                Safe(sb, t => StrArr(t, "dis0", a["disableElements"].AsArray<string>(null)));
                Safe(sb, t => StrArr(t, "keep0", a["keepElements"].AsArray<string>(null)));
            }
            Safe(sb, t =>
            {
                IAttachableToEntity att = IAttachableToEntity.FromCollectible(c);
                if (att == null) return;
                var st = new ItemStack(c);
                t.Append(",\"att\":{\"x\":1");
                Str(t, "cat", att.GetCategoryCode(st));
                ShapeJson(t, "sh", att.GetAttachedShape(st, "default"));
                StrArr(t, "dis", att.GetDisableElements(st));
                StrArr(t, "keep", att.GetKeepElements(st));
                t.Append('}');
            });
        }

        void Def(StringBuilder sb, CollectibleObject c, ref bool first)
        {
            if (c == null || c.Code == null || c.IsMissing) return;
            if (!first) sb.Append(',');
            first = false;
            Block b = c as Block;
            Item it = c as Item;
            sb.Append("{\"c\":").Append(S(c.Code.ToString())).Append(",\"k\":\"").Append(b != null ? 'b' : 'i').Append('"');
            if (it != null)
            {
                Safe(sb, t => ShapeJson(t, "sh", it.Shape));
                Safe(sb, t => TexJson(t, "tx", it, "Textures"));
                Safe(sb, t => { if (it.FirstTexture != null && it.FirstTexture.Base != null) Str(t, "ft", it.FirstTexture.Base.ToString()); });
            }
            else
            {
                Safe(sb, t => ShapeJson(t, "sh", b.ShapeInventory ?? b.Shape));
                Safe(sb, t => TexJson(t, "tx", b, "Textures"));
                Safe(sb, t => TexJson(t, "txi", b, "TexturesInventory"));
                sb.Append(",\"dt\":").Append(S(b.DrawType.ToString()));
                if (b.ClimateColorMap != null) sb.Append(",\"tint\":").Append(S(b.ClimateColorMap));
            }
            Safe(sb, t =>
            {
                ModelTransform g = c.GuiTransform;
                if (g == null) return;
                t.Append(",\"g\":{\"x\":1");
                Vec(t, "t", g.Translation);
                Vec(t, "r", g.Rotation);
                Vec(t, "o", g.Origin);
                Vec(t, "s", g.ScaleXYZ);
                t.Append('}');
            });
            Safe(sb, t => WearJson(t, c));
            sb.Append('}');
        }

        void DumpItemDefs()
        {
            try
            {
                var sb = new StringBuilder("[");
                bool first = true;
                foreach (Item it in sapi.World.Items) Def(sb, it, ref first);
                foreach (Block b in sapi.World.Blocks) Def(sb, b, ref first);
                sb.Append(']');
                string path = Path.Combine(GamePaths.DataPath, "admin-itemdefs.json");
                File.WriteAllText(path, sb.ToString());
                sapi.Logger.Notification("[AdminLink] item definitions written: " + path);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[AdminLink] item definitions failed: " + e);
            }
        }

        // ---- player state, every 2 seconds and after each command ----

        void Tick(float dt)
        {
            try
            {
                EntityPos spawn = sapi.World.DefaultSpawnPosition;
                var sb = new StringBuilder();
                sb.Append("{\"ts\":").Append(N(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0));
                sb.Append(",\"ver\":").Append(S(Version));
                sb.Append(",\"world\":").Append(S(sapi.World.SavegameIdentifier));
                sb.Append(",\"spawn\":[").Append(N(spawn.X)).Append(',').Append(N(spawn.Y)).Append(',').Append(N(spawn.Z)).Append(']');
                sb.Append(",\"mapSize\":[").Append(sapi.WorldManager.MapSizeX).Append(',').Append(sapi.WorldManager.MapSizeY)
                  .Append(',').Append(sapi.WorldManager.MapSizeZ).Append(']');
                sb.Append(",\"date\":").Append(S(sapi.World.Calendar.PrettyDate()));
                Safe(sb, Calendar);
                Safe(sb, Mounts);
                sb.Append(",\"players\":[");
                bool first = true;
                foreach (IPlayer p in sapi.World.AllOnlinePlayers)
                {
                    var sp = p as IServerPlayer;
                    if (sp == null || p.Entity == null || sp.ConnectionState != EnumClientState.Playing) continue;
                    if (!first) sb.Append(',');
                    first = false;
                    Describe(sp, sb);
                }
                sb.Append("]}");
                File.WriteAllText(tmpPath, sb.ToString());
                File.Move(tmpPath, outPath, true);
                WriteSettings(false);
                failedInRow = 0;
            }
            catch (Exception e)
            {
                // The panel holds the file open for a moment now and then (Windows will not replace it then): the next
                // write in 2 s goes through. Only a run of failures is worth a warning.
                if (++failedInRow == 5) sapi.Logger.Warning("[AdminLink] no players' file written for 10 s: " + e);
            }
        }

        void Describe(IServerPlayer p, StringBuilder sb)
        {
            EntityPos pos = p.Entity.Pos;
            Vec3f look = pos.GetViewVector();
            sb.Append("{\"name\":").Append(S(p.PlayerName));
            sb.Append(",\"uid\":").Append(S(p.PlayerUID));
            sb.Append(",\"x\":").Append(N(pos.X)).Append(",\"y\":").Append(N(pos.Y)).Append(",\"z\":").Append(N(pos.Z));
            sb.Append(",\"lookX\":").Append(N(look.X)).Append(",\"lookY\":").Append(N(look.Y)).Append(",\"lookZ\":").Append(N(look.Z));
            sb.Append(",\"mode\":").Append(S(p.WorldData.CurrentGameMode.ToString()));
            sb.Append(",\"ping\":").Append(N(Math.Round(p.Ping * 1000)));
            sb.Append(",\"alive\":").Append(p.Entity.Alive ? "true" : "false");
            sb.Append(",\"active\":").Append(p.InventoryManager.ActiveHotbarSlotNumber);
            Safe(sb, t =>
            {
                string cls = p.Entity.WatchedAttributes.GetString("characterClass");
                if (cls == null) return;
                Str(t, "cls", cls);
                Str(t, "clsName", Lang.Get("characterclass-" + cls));
            });
            Safe(sb, t =>
            {
                // Chosen look of the character (skin, hair, face...), for the figure in the panel.
                ITreeAttribute skin = p.Entity.WatchedAttributes.GetTreeAttribute("skinConfig");
                ITreeAttribute applied = skin == null ? null : skin.GetTreeAttribute("appliedParts");
                if (applied != null) t.Append(",\"skin\":").Append(applied.ToJsonToken());
            });
            Safe(sb, t =>
            {
                // Seasons are mirrored in the southern hemisphere, and the temperature is the player's own.
                BlockPos bp = pos.AsBlockPos;
                t.Append(",\"season\":").Append(S(sapi.World.Calendar.GetSeason(bp).ToString()));
                t.Append(",\"hemi\":").Append(S(sapi.World.Calendar.GetHemisphere(bp).ToString()));
                ClimateCondition c = sapi.World.BlockAccessor.GetClimateAt(bp, EnumGetClimateMode.NowValues);
                if (c != null) t.Append(",\"temp\":").Append(N1(c.Temperature));
            });
            ITreeAttribute health = p.Entity.WatchedAttributes.GetTreeAttribute("health");
            if (health != null)
            {
                sb.Append(",\"hp\":").Append(N(health.GetFloat("currenthealth")));
                sb.Append(",\"hpMax\":").Append(N(health.GetFloat("maxhealth")));
            }
            ITreeAttribute hunger = p.Entity.WatchedAttributes.GetTreeAttribute("hunger");
            if (hunger != null)
            {
                sb.Append(",\"food\":").Append(N(hunger.GetFloat("currentsaturation")));
                sb.Append(",\"foodMax\":").Append(N(hunger.GetFloat("maxsaturation")));
            }
            sb.Append(",\"inv\":{");
            bool firstInv = true;
            foreach (string name in Inventories)
            {
                IInventory inv = p.InventoryManager.GetOwnInventory(name);
                if (inv == null) continue;
                if (!firstInv) sb.Append(',');
                firstInv = false;
                sb.Append(S(name)).Append(":{\"size\":").Append(inv.Count).Append(",\"slots\":[");
                bool firstSlot = true;
                for (int i = 0; i < inv.Count; i++)
                {
                    ItemSlot slot = inv[i];
                    ItemStack st = slot == null ? null : slot.Itemstack;
                    if (st == null || st.Collectible == null) continue;
                    if (!firstSlot) sb.Append(',');
                    firstSlot = false;
                    sb.Append("{\"i\":").Append(i);
                    sb.Append(",\"code\":").Append(S(st.Collectible.Code.ToString()));
                    sb.Append(",\"name\":").Append(S(st.GetName()));
                    sb.Append(",\"n\":").Append(st.StackSize);
                    sb.Append(",\"cls\":").Append(S(st.Class.ToString()));
                    int max = st.Collectible.GetMaxDurability(st);
                    if (max > 1)
                    {
                        sb.Append(",\"dur\":").Append(st.Collectible.GetRemainingDurability(st));
                        sb.Append(",\"durMax\":").Append(max);
                    }
                    Safe(sb, t => Metalwork(t, st));
                    Safe(sb, t => Str(t, "info", PanelItems.Info(slot, sapi.World)));
                    sb.Append('}');
                }
                sb.Append("]}");
            }
            sb.Append("}}");
        }

        static readonly System.Reflection.FieldInfo QuenchMetal = typeof(CollectibleBehaviorQuenchable).GetField("metalProps",
            System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance);

        /// <summary>
        /// For the item tip in the panel (15.10: see the quenching of items and heads there): how hot the piece
        /// is (temp, °C), the game's quench record of a quenchable piece (quench: times quenched q and tempered t, power
        /// and durability gain, chance to shatter, state settled/quench/temper/overheat, clay coat, the metal's quench and
        /// temper ranges) and the buffs a finished tool took over from its head (buffs: code, stat, multiplier, flat).
        /// ClaudeBot writes the same fields for the bots' items (State.cs).
        /// </summary>
        void Metalwork(StringBuilder sb, ItemStack st)
        {
            ITreeAttribute a = st.Attributes;
            if (a == null) return;
            if (a["temperature"] is ITreeAttribute)
            {
                float t = st.Collectible.GetTemperature(sapi.World, st);
                if (t >= 30) sb.Append(",\"temp\":").Append((int)Math.Round(t));
            }
            CollectibleBehaviorQuenchable qb = st.Collectible.GetBehavior<CollectibleBehaviorQuenchable>();
            if (qb != null || a.HasAttribute("quenchIteration") || a.HasAttribute("temperIteration") || a.HasAttribute("powervalue") || a.HasAttribute("durationbonus"))
            {
                sb.Append(",\"quench\":{\"q\":").Append(a.GetInt("quenchIteration")).Append(",\"t\":").Append(a.GetInt("temperIteration"));
                sb.Append(",\"pow\":").Append(N(a.GetFloat("powervalue"))).Append(",\"dur\":").Append(N(a.GetFloat("durationbonus")));
                sb.Append(",\"st\":").Append(S(a.GetString("metalworkingstate", "settled")));
                if (qb != null) sb.Append(",\"shatter\":").Append(N(qb.GetShatterChance(sapi.World, st)));
                if (a.GetBool("clayCovered")) sb.Append(",\"clay\":true");
                object m = qb == null || QuenchMetal == null ? null : QuenchMetal.GetValue(qb);
                if (m != null)
                {
                    System.Func<string, int> f = name =>
                    {
                        System.Reflection.FieldInfo fi = m.GetType().GetField(name);
                        return fi == null ? 0 : (int)fi.GetValue(m);
                    };
                    sb.Append(",\"range\":[").Append(f("quenchMinTemp")).Append(',').Append(f("quenchMaxTemp")).Append(',')
                        .Append(f("temperMinTemp")).Append(',').Append(f("temperMaxTemp")).Append(']');
                }
                sb.Append('}');
            }
            ITreeAttribute buffs = a.GetTreeAttribute("buffs");
            if (buffs == null) return;
            var list = new StringBuilder();
            for (int i = 0; i < 32; i++)         // the game numbers them 0, 1, 2… (CollectibleBehaviorBuffable)
            {
                ITreeAttribute b = buffs.GetTreeAttribute(i.ToString());
                if (b == null) continue;
                if (list.Length > 0) list.Append(',');
                list.Append("{\"code\":").Append(S(b.GetString("code"))).Append(",\"stat\":").Append(S(b.GetString("statcode")));
                list.Append(",\"mul\":").Append(N(b.GetFloat("multiplier")));
                if (b.GetFloat("flatchange") != 0) list.Append(",\"flat\":").Append(N(b.GetFloat("flatchange")));
                if (b.GetInt("durability") > 0) list.Append(",\"left\":").Append(b.GetInt("durability"));
                list.Append('}');
            }
            if (list.Length > 0) sb.Append(",\"buffs\":[").Append(list).Append(']');
        }

        // ---- calendar and seasons, for the season bar in the panel ----

        double lastDays = -1;           // game days at the previous tick: tells whether game time is moving
        string yearTemps;               // night and day temperatures at the spawn for every day of yearTempsFor
        int yearTempsFor = int.MinValue;

        static readonly System.Reflection.FieldInfo OwnersField = typeof(ModSystemEntityOwnership).GetField("OwnerShipsByPlayerUid");

        /// <summary>
        /// The players' own mounts (the medallion claims one per player: ModSystemEntityOwnership), for the map: where the
        /// body is when loaded, else where the game last saw it; facing as the bots' (sin/cos of the yaw). The game's list
        /// is a Dictionary-typed field: by reflection, the game's compiler cannot take it in a signature.
        /// </summary>
        void Mounts(StringBuilder sb)
        {
            var own = sapi.ModLoader.GetModSystem<ModSystemEntityOwnership>();
            var all = own == null || OwnersField == null ? null
                : OwnersField.GetValue(own) as System.Collections.Generic.Dictionary<string, System.Collections.Generic.Dictionary<string, EntityOwnership>>;
            if (all == null) return;
            sb.Append(",\"mounts\":[");
            bool first = true;
            foreach (var byPlayer in all)
            {
                if (byPlayer.Value == null) continue;
                string owner = sapi.PlayerData.GetPlayerDataByUid(byPlayer.Key)?.LastKnownPlayername;
                foreach (var kv in byPlayer.Value)
                {
                    EntityOwnership o = kv.Value;
                    if (o == null) continue;
                    Entity e = sapi.World.GetEntityById(o.EntityId);
                    EntityPos pos = e != null && e.Alive ? e.ServerPos : o.Pos;
                    if (pos == null) continue;
                    if (!first) sb.Append(',');
                    first = false;
                    sb.Append("{\"id\":").Append(o.EntityId);
                    sb.Append(",\"name\":").Append(S(e != null ? e.GetName() : o.Name));
                    if (e != null) sb.Append(",\"code\":").Append(S(e.Code.ToShortString()));
                    sb.Append(",\"group\":").Append(S(kv.Key));
                    sb.Append(",\"owner\":").Append(S(owner ?? byPlayer.Key));
                    sb.Append(",\"x\":").Append(N(pos.X)).Append(",\"y\":").Append(N(pos.Y)).Append(",\"z\":").Append(N(pos.Z));
                    sb.Append(",\"lookX\":").Append(N(Math.Sin(pos.Yaw))).Append(",\"lookZ\":").Append(N(Math.Cos(pos.Yaw)));
                    sb.Append(",\"loaded\":").Append(e != null ? "true" : "false");
                    sb.Append('}');
                }
            }
            sb.Append(']');
        }

        void Calendar(StringBuilder sb)
        {
            IGameCalendar cal = sapi.World.Calendar;
            double days = cal.TotalDays;
            sb.Append(",\"cal\":{\"days\":").Append(days.ToString("0.#####", CultureInfo.InvariantCulture));
            sb.Append(",\"dpm\":").Append(cal.DaysPerMonth).Append(",\"hpd\":").Append(N(cal.HoursPerDay));
            sb.Append(",\"hour\":").Append(N(cal.HourOfDay));
            // Game seconds per real second: a game day lasts 3600 * hpd / speed real seconds.
            sb.Append(",\"speed\":").Append(N(cal.SpeedOfTime * cal.CalendarSpeedMul));
            // The calendar stands still while nobody is online (unless PassTimeWhenEmpty) or after /time stop.
            if (lastDays >= 0) sb.Append(",\"run\":").Append(days != lastDays ? "true" : "false");
            lastDays = days;
            sb.Append(",\"moon\":").Append((int)cal.MoonPhase);
            if (cal.SeasonOverride.HasValue) sb.Append(",\"fixed\":").Append(N(cal.SeasonOverride.Value));
            BlockPos home = sapi.World.DefaultSpawnPosition.AsBlockPos;
            Safe(sb, t =>
            {
                t.Append(",\"home\":{\"x\":").Append(home.X).Append(",\"y\":").Append(home.Y).Append(",\"z\":").Append(home.Z);
                IGameCalendar c = sapi.World.Calendar;
                t.Append(",\"lat\":").Append(N(c.OnGetLatitude(home.Z)));
                t.Append(",\"hemi\":").Append(S(c.GetHemisphere(home).ToString()));
                t.Append(",\"season\":").Append(S(c.GetSeason(home).ToString()));
                t.Append(",\"seasonRel\":").Append(N(c.GetSeasonRel(home)));
                ClimateCondition now = sapi.World.BlockAccessor.GetClimateAt(home, EnumGetClimateMode.NowValues);
                if (now != null) t.Append(",\"temp\":").Append(N1(now.Temperature));
                Safe(t, u => YearTemps(u, home, days));
                t.Append('}');
            });
            Safe(sb, t => Points(t, days));
            sb.Append('}');
        }

        // ---- the admin's points (admin-cal-points.json from the panel: [{"id","name","x","z"}, ...]) ----
        // Each gets the same as the spawn: latitude, hemisphere, season, temperature now, and the year's night and day
        // temperatures (computed once a game year per point, when its region is loaded; an unloaded one is asked to load).
        string pointsSrc;
        long pointsAt;
        JsonPoint[] points = new JsonPoint[0];
        readonly System.Collections.Generic.Dictionary<string, string> pointYear = new System.Collections.Generic.Dictionary<string, string>();
        readonly System.Collections.Generic.Dictionary<string, int> pointYearFor = new System.Collections.Generic.Dictionary<string, int>();

        class JsonPoint { public string id, name; public int x, z; }

        void ReadPoints()
        {
            string path = Path.Combine(GamePaths.DataPath, "admin-cal-points.json");
            if (!File.Exists(path)) { points = new JsonPoint[0]; return; }
            long at = File.GetLastWriteTimeUtc(path).Ticks;
            if (at == pointsAt) return;
            pointsAt = at;
            string text = File.ReadAllText(path);
            if (text == pointsSrc) return;
            pointsSrc = text;
            var arr = Newtonsoft.Json.Linq.JArray.Parse(text);
            var list = new JsonPoint[arr.Count];
            for (int i = 0; i < arr.Count; i++)
            {
                var o = arr[i];
                list[i] = new JsonPoint { id = (string)o["id"] ?? i.ToString(), name = (string)o["name"] ?? "",
                                          x = (int)o["x"], z = (int)o["z"] };
            }
            points = list;
        }

        void Points(StringBuilder t, double days)
        {
            ReadPoints();
            if (points.Length == 0) return;
            IGameCalendar c = sapi.World.Calendar;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            t.Append(",\"points\":[");
            for (int i = 0; i < points.Length; i++)
            {
                JsonPoint pt = points[i];
                if (i > 0) t.Append(',');
                t.Append("{\"id\":").Append(S(pt.id)).Append(",\"name\":").Append(S(pt.name));
                t.Append(",\"x\":").Append(pt.x).Append(",\"z\":").Append(pt.z);
                int y = ba.GetRainMapHeightAt(pt.x, pt.z);
                var pos = new BlockPos(pt.x, y > 0 ? y : sapi.World.SeaLevel, pt.z, 0);
                ClimateCondition now = ba.GetClimateAt(pos, EnumGetClimateMode.NowValues);
                if (now == null)
                {
                    int cs = GlobalConstants.ChunkSize;
                    sapi.WorldManager.LoadChunkColumnPriority(pt.x / cs, pt.z / cs);
                    t.Append(",\"loaded\":false}");
                    continue;
                }
                t.Append(",\"y\":").Append(pos.Y);
                t.Append(",\"lat\":").Append(N(c.OnGetLatitude(pos.Z)));
                t.Append(",\"hemi\":").Append(S(c.GetHemisphere(pos).ToString()));
                t.Append(",\"season\":").Append(S(c.GetSeason(pos).ToString()));
                t.Append(",\"seasonRel\":").Append(N(c.GetSeasonRel(pos)));
                t.Append(",\"temp\":").Append(N1(now.Temperature));
                t.Append(",\"rain\":").Append(N(now.Rainfall));
                int dpy = c.DaysPerYear, year = (int)Math.Floor(days / dpy);
                string key = pt.x + "," + pt.z;
                int had;
                if (!pointYearFor.TryGetValue(key, out had) || had != year)
                {
                    double hpd = c.HoursPerDay;
                    var night = new StringBuilder();
                    var day = new StringBuilder();
                    for (int d = 0; d < dpy; d++)
                    {
                        double start = (double)year * dpy + d;
                        if (d > 0) { night.Append(','); day.Append(','); }
                        night.Append(N1(ba.GetClimateAt(pos, EnumGetClimateMode.ForSuppliedDate_TemperatureOnly, start + 4 / hpd).Temperature));
                        day.Append(N1(ba.GetClimateAt(pos, EnumGetClimateMode.ForSuppliedDate_TemperatureOnly, start + 16 / hpd).Temperature));
                    }
                    pointYear[key] = ",\"year\":" + year + ",\"night\":[" + night + "],\"day\":[" + day + "]";
                    pointYearFor[key] = year;
                }
                t.Append(pointYear[key]).Append('}');
            }
            t.Append(']');
        }

        /// <summary>
        /// Night (4:00, the coldest hour) and day (16:00, the warmest) temperature of every day of the current
        /// game year at the spawn, as the game's own climate gives it. For an unloaded region the game answers
        /// a placeholder 4 °C, so the year is computed only once the spawn region is loaded.
        /// </summary>
        void YearTemps(StringBuilder t, BlockPos pos, double days)
        {
            IGameCalendar cal = sapi.World.Calendar;
            int dpy = cal.DaysPerYear, year = (int)Math.Floor(days / dpy);
            if (yearTemps == null || yearTempsFor != year)
            {
                IBlockAccessor ba = sapi.World.BlockAccessor;
                if (ba.GetClimateAt(pos, EnumGetClimateMode.NowValues) == null) return;
                double hpd = cal.HoursPerDay;
                var night = new StringBuilder();
                var day = new StringBuilder();
                for (int d = 0; d < dpy; d++)
                {
                    double start = (double)year * dpy + d;
                    if (d > 0) { night.Append(','); day.Append(','); }
                    night.Append(N1(ba.GetClimateAt(pos, EnumGetClimateMode.ForSuppliedDate_TemperatureOnly, start + 4 / hpd).Temperature));
                    day.Append(N1(ba.GetClimateAt(pos, EnumGetClimateMode.ForSuppliedDate_TemperatureOnly, start + 16 / hpd).Temperature));
                }
                yearTemps = ",\"year\":" + year + ",\"night\":[" + night + "],\"day\":[" + day + "]";
                yearTempsFor = year;
            }
            t.Append(yearTemps);
        }

        // ---- commands from the panel ----

        ClaudeBot.FolderWatch cmdIn;    // the data folder looked at when something came into it (FolderWatch.cs; 28.11 stage Г)

        void PollCommand(float dt)
        {
            if (cmdIn == null) cmdIn = new ClaudeBot.FolderWatch(GamePaths.DataPath, "admin-cmd.txt");
            if (!cmdIn.Due() || !File.Exists(cmdPath)) return;
            string text;
            try
            {
                text = File.ReadAllText(cmdPath);
                File.Delete(cmdPath);
            }
            catch
            {
                cmdIn.Again();
                return;     // the panel is replacing the file right now, take it on the next tick
            }
            int nl = text.IndexOf('\n');
            string[] a = (nl < 0 ? text : text.Substring(0, nl)).TrimEnd('\r').Split('\t');
            if (a.Length < 2 || a[0].Length == 0) return;
            string res;
            try
            {
                res = Execute(a);
            }
            catch (Exception e)
            {
                res = "err\texception\t" + e.Message;
                sapi.Logger.Warning("[AdminLink] command " + a[1] + " failed: " + e);
            }
            Tick(0);        // fresh player state first: the panel reads it as soon as it sees the result
            WriteSettings(true);
            try
            {
                File.WriteAllText(resPath + ".tmp", a[0] + "\t" + res.Replace('\n', ' ').Replace('\r', ' '));
                File.Move(resPath + ".tmp", resPath, true);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[AdminLink] cannot write command result: " + e.Message);
            }
        }

        string Execute(string[] a)
        {
            switch (a[1])
            {
                case "ping":
                    return "ok\t" + Version;
                case "exec":
                    if (a.Length < 3 || a[2].Length == 0) return "err\tbad-args";
                    sapi.InjectConsole(a[2]);
                    return "ok";
                case "move":
                    return Move(a);
                case "selftest":
                    return SelfTest();
                case "tp":
                    return Teleport(a);
                case "wcset":
                    return WorldSet(a);
                case "scset":
                    if (a.Length < 4) return "err\tbad-args";
                    return SetServer(a[2], a[3]);
                default:
                    return "err\tunknown-verb";
            }
        }

        // ---- teleport a player onto the ground at a column (the panel's «перенести» on the map) ----
        // id 	 tp 	 <player name> 	 x 	 z — the column is loaded first, then the player stands on its top block.
        string Teleport(string[] a)
        {
            if (a.Length < 5) return "err	bad-args";
            IServerPlayer pl = null;
            foreach (IServerPlayer p in sapi.World.AllOnlinePlayers)
                if (string.Equals(p.PlayerName, a[2], StringComparison.OrdinalIgnoreCase)) pl = p;
            if (pl == null || pl.Entity == null) return "err	no-such-player";
            int x, z;
            if (!int.TryParse(a[3], out x) || !int.TryParse(a[4], out z)) return "err	bad-args";
            int cs = GlobalConstants.ChunkSize;
            sapi.WorldManager.LoadChunkColumnPriority(x / cs, z / cs, new ChunkLoadOptions
            {
                OnLoaded = () => sapi.Event.EnqueueMainThreadTask(() =>
                {
                    int y = sapi.World.BlockAccessor.GetRainMapHeightAt(x, z);
                    pl.Entity.TeleportToDouble(x + 0.5, y + 1.05, z + 0.5);
                }, "adminlink-tp")
            });
            return "ok";
        }

        // ---- world and server settings ----

        string SettingsPath => Path.Combine(GamePaths.DataPath, "admin-worldconfig.json");
        string PendingPath => Path.Combine(GamePaths.DataPath, "admin-settings-pending.txt");

        /// <summary>
        /// Settings the panel queued while the server was down ("world|server", key, value per line). StartPre
        /// runs before any mod system starts, and the savegame with its world configuration is loaded by then,
        /// so the queued values are what the game reads on this start.
        /// </summary>
        public override void StartPre(ICoreAPI api)
        {
            if (api.Side != EnumAppSide.Server) return;
            sapi = (ICoreServerAPI)api;
            string path = PendingPath;
            if (!File.Exists(path)) return;
            try
            {
                foreach (string raw in File.ReadAllLines(path))
                {
                    string[] a = raw.Split('\t');
                    if (a.Length < 3) continue;
                    string res = a[0] == "world" ? SetWorld(a[1], a[2])
                        : a[0] == "server" && a[1] == "EntitySpawning" ? SetEntitySpawning(a[2]) : "err\tunknown";
                    sapi.Logger.Notification("[AdminLink] queued setting " + a[0] + " " + a[1] + " = " + a[2] + ": " + res.Replace('\t', ' '));
                }
                File.Delete(path);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[AdminLink] queued settings failed: " + e);
            }
        }

        static System.Collections.Generic.List<WorldConfigurationAttribute> attrs;

        System.Collections.Generic.List<WorldConfigurationAttribute> Attrs()
        {
            if (attrs != null) return attrs;
            var list = new System.Collections.Generic.List<WorldConfigurationAttribute>();
            foreach (Mod mod in sapi.ModLoader.Mods)
            {
                if (mod.WorldConfig == null || mod.WorldConfig.WorldConfigAttributes == null) continue;
                foreach (WorldConfigurationAttribute at in mod.WorldConfig.WorldConfigAttributes)
                {
                    if (at != null && at.Code != null) list.Add(at);
                }
            }
            attrs = list;
            return list;
        }

        WorldConfigurationAttribute FindAttr(string code)
        {
            foreach (WorldConfigurationAttribute at in Attrs())
            {
                if (at.Code.Equals(code, StringComparison.InvariantCultureIgnoreCase)) return at;
            }
            return null;
        }

        static string ValueText(IAttribute a)
        {
            object v = a == null ? null : a.GetValue();
            return v == null ? "" : v is bool ? ((bool)v ? "true" : "false") : Convert.ToString(v, CultureInfo.InvariantCulture);
        }

        /// <summary>Same typing as the game's /worldconfig command; like the command, it takes effect after a restart.</summary>
        string SetWorld(string code, string value)
        {
            WorldConfigurationAttribute at = FindAttr(code);
            if (at == null) return "err\tno-such-setting";
            if (at.Code == "worldWidth" || at.Code == "worldLength") return "err\tnot-changeable";
            ITreeAttribute cfg = sapi.World.Config;
            string before = cfg.HasAttribute(at.Code) ? ValueText(cfg[at.Code]) : "(default " + at.Default + ")";
            switch (at.DataType)
            {
                case EnumDataType.Bool:
                    cfg.SetBool(at.Code, value.ToBool());
                    break;
                case EnumDataType.DoubleInput:
                case EnumDataType.DoubleRange:
                    cfg.SetDouble(at.Code, value.ToDouble());
                    break;
                case EnumDataType.IntInput:
                case EnumDataType.IntRange:
                    cfg.SetInt(at.Code, value.ToInt());
                    break;
                default:
                    cfg.SetString(at.Code, value);
                    break;
            }
            string line = "[AdminLink] panel set world config " + at.Code + ": " + before + " -> " + ValueText(cfg[at.Code]);
            sapi.Logger.Audit(line);
            sapi.Logger.Notification(line);
            return "ok";
        }

        // id, "wcset", key, value[, key, value...]: several settings at once (a preset).
        string WorldSet(string[] a)
        {
            if (a.Length < 4 || a.Length % 2 != 0) return "err\tbad-args";
            for (int i = 2; i + 1 < a.Length; i += 2)
            {
                string res = SetWorld(a[i], a[i + 1]);
                if (!res.StartsWith("ok")) return res + "\t" + a[i];
            }
            return "ok";
        }

        string SetEntitySpawning(string value)
        {
            sapi.WorldManager.SaveGame.EntitySpawning = value.ToBool();
            return "ok";
        }

        // Panel key -> subcommand of the game's /serverconfig, which also saves serverconfig.json.
        static readonly string[] ServerKeys = { "ServerName", "WelcomeMessage", "MaxClients", "WhitelistMode", "AllowPvP",
            "PassTimeWhenEmpty", "KickClientsAfterAfkSeconds", "EntitySpawning", "MaxChunkRadius", "Password" };
        static readonly string[] ServerSubs = { "name", "welcome", "maxclients", "whitelistmode", "allowpvp",
            "passtimewhenempty", "afkkickseconds", "entityspawning", "maxchunkradius", "password" };

        string SetServer(string key, string value)
        {
            int i = Array.IndexOf(ServerKeys, key);
            if (i < 0) return "err\tno-such-setting";
            if (key == "Password")
            {
                // Not through /serverconfig: the game would write the password into the server and audit logs.
                sapi.Server.Config.Password = value;
                sapi.Server.MarkConfigDirty();
                sapi.Logger.Notification("[AdminLink] panel " + (value.Length == 0 ? "removed the server password" : "changed the server password"));
                return "ok\t" + ServerValue(key);
            }
            string before = ServerValue(key);
            sapi.InjectConsole("/serverconfig " + ServerSubs[i] + " " + value);
            string after = ServerValue(key);
            sapi.Logger.Notification("[AdminLink] panel set server config " + key + ": " + before + " -> " + after);
            return "ok\t" + after;
        }

        string ServerValue(string key)
        {
            if (key == "EntitySpawning") return sapi.WorldManager.SaveGame.EntitySpawning ? "true" : "false";
            if (key == "Password") return string.IsNullOrEmpty(sapi.Server.Config.Password) ? "false" : "true";   // never the password itself
            object v = Member(sapi.Server.Config, key);
            return v == null ? "" : v is bool ? ((bool)v ? "true" : "false") : Convert.ToString(v, CultureInfo.InvariantCulture);
        }

        string ServerJson()
        {
            var sb = new StringBuilder("{");
            for (int i = 0; i < ServerKeys.Length; i++)
            {
                string key = ServerKeys[i], v = "";
                try { v = ServerValue(key); } catch { continue; }
                if (sb.Length > 1) sb.Append(',');
                sb.Append(S(key == "Password" ? "HasPassword" : key)).Append(':');
                if (v == "true" || v == "false") sb.Append(v);
                else
                {
                    double d;
                    bool number = key == "MaxClients" || key == "KickClientsAfterAfkSeconds" || key == "MaxChunkRadius";
                    if (number && double.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out d)) sb.Append(N(d));
                    else sb.Append(S(v));
                }
            }
            return sb.Append('}').ToString();
        }

        /// <summary>Stored values of every defined world setting; settings never set are left out (default applies).</summary>
        string ValuesJson()
        {
            ITreeAttribute cfg = sapi.World.Config;
            var sb = new StringBuilder("{");
            foreach (WorldConfigurationAttribute at in Attrs())
            {
                if (!cfg.HasAttribute(at.Code)) continue;
                if (sb.Length > 1) sb.Append(',');
                object v = cfg[at.Code].GetValue();
                sb.Append(S(at.Code)).Append(':');
                if (v is bool) sb.Append((bool)v ? "true" : "false");
                else sb.Append(S(ValueText(cfg[at.Code])));
            }
            return sb.Append('}').ToString();
        }

        static string L(string key, string fallback)
        {
            string v = Lang.Get(key);
            return v == null || v == key || v.EndsWith(":" + key) ? fallback : v;
        }

        string AttrJson(WorldConfigurationAttribute at, string modId)
        {
            var t = new StringBuilder("{");
            t.Append("\"code\":").Append(S(at.Code));
            t.Append(",\"cat\":").Append(S(at.Category ?? ""));
            t.Append(",\"catName\":").Append(S(L("worldconfig-category-" + at.Category, at.Category ?? "")));
            t.Append(",\"type\":").Append(S(at.DataType.ToString()));
            t.Append(",\"def\":").Append(S(at.Default ?? ""));
            t.Append(",\"createOnly\":").Append(at.OnlyDuringWorldCreate ? "true" : "false");
            t.Append(",\"hidden\":").Append(at.OnCustomizeScreen ? "false" : "true");
            t.Append(",\"name\":").Append(S(L("worldattribute-" + at.Code, at.Code)));
            t.Append(",\"desc\":").Append(S(L("worldattribute-" + at.Code + "-desc", "")));
            t.Append(",\"mod\":").Append(S(modId));
            if (at.Values != null)
            {
                var vals = new StringBuilder();
                var names = new StringBuilder();
                for (int i = 0; i < at.Values.Length; i++)
                {
                    if (at.SkipValues != null && Array.IndexOf(at.SkipValues, at.Values[i]) >= 0) continue;
                    string raw = at.Names != null && i < at.Names.Length ? at.Names[i] : at.Values[i];
                    if (vals.Length > 0) { vals.Append(','); names.Append(','); }
                    vals.Append(S(at.Values[i]));
                    names.Append(S(L("worldconfig-" + at.Code + "-" + raw, raw)));
                }
                t.Append(",\"values\":[").Append(vals).Append("],\"names\":[").Append(names).Append(']');
            }
            return t.Append('}').ToString();
        }

        string DefsJson()
        {
            var sb = new StringBuilder("{\"attrs\":[");
            int n = 0;
            foreach (Mod mod in sapi.ModLoader.Mods)
            {
                if (mod.WorldConfig == null || mod.WorldConfig.WorldConfigAttributes == null) continue;
                foreach (WorldConfigurationAttribute at in mod.WorldConfig.WorldConfigAttributes)
                {
                    if (at == null || at.Code == null) continue;
                    try
                    {
                        string one = AttrJson(at, mod.Info == null ? "" : mod.Info.ModID);
                        sb.Append(n++ > 0 ? "," : "").Append(one);
                    }
                    catch { }
                }
            }
            sb.Append("],\"presets\":[");
            n = 0;
            foreach (Mod mod in sapi.ModLoader.Mods)
            {
                if (mod.WorldConfig == null || mod.WorldConfig.PlayStyles == null) continue;
                foreach (PlayStyle ps in mod.WorldConfig.PlayStyles)
                {
                    if (ps == null || ps.Code == null) continue;
                    try
                    {
                        string cfg = ps.WorldConfig == null ? "{}" : ps.WorldConfig.ToString();
                        string one = "{\"code\":" + S(ps.Code) + ",\"list\":" + S(ps.PlayListCode ?? "")
                            + ",\"name\":" + S(L("playstyle-" + ps.LangCode, ps.Code))
                            + ",\"desc\":" + S(L("playstyle-desc-" + ps.LangCode, "")) + ",\"config\":" + cfg + "}";
                        sb.Append(n++ > 0 ? "," : "").Append(one);
                    }
                    catch { }
                }
            }
            return sb.Append("]}").ToString();
        }

        /// <summary>Rewrites admin-worldconfig.json when a value changed (or when forced).</summary>
        void WriteSettings(bool force)
        {
            if (settingsDefs == null) return;           // not in RunGame yet
            try
            {
                string current = ValuesJson(), server = ServerJson();
                string sig = current + server;
                if (!force && sig == settingsSig) return;
                settingsSig = sig;
                var sb = new StringBuilder("{\"ver\":").Append(S(Version));
                sb.Append(",\"ts\":").Append(N(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0));
                sb.Append(",\"world\":").Append(S(sapi.World.SavegameIdentifier));
                sb.Append(",\"playStyle\":").Append(S(sapi.WorldManager.SaveGame.PlayStyle ?? ""));
                sb.Append(",\"active\":").Append(activeValues ?? current);
                sb.Append(",\"current\":").Append(current);
                sb.Append(",\"server\":").Append(server);
                sb.Append(",\"defs\":").Append(settingsDefs);
                sb.Append('}');
                File.WriteAllText(SettingsPath + ".tmp", sb.ToString());
                File.Move(SettingsPath + ".tmp", SettingsPath, true);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[AdminLink] cannot write settings: " + e.Message);
            }
        }

        static string CodeOf(ItemSlot slot) => PanelItems.CodeOf(slot);

        /// <summary>The game's two steps of a click on a slot holding a stack (PanelItems.Move, the same as the bots').</summary>
        string DoMove(ItemSlot from, ItemSlot to) => PanelItems.Move(sapi.World, from, to, null, null);

        // id, "move", player uid, from inventory, from slot, to inventory, to slot, expected source code,
        // expected target code ("-" = empty). The expected codes guard against acting on a stale picture.
        string Move(string[] a)
        {
            if (a.Length < 9) return "err\tbad-args";
            IServerPlayer p = sapi.World.PlayerByUid(a[2]) as IServerPlayer;
            if (p == null || p.Entity == null || p.ConnectionState != EnumClientState.Playing) return "err\toffline";
            IInventory fi = p.InventoryManager.GetOwnInventory(a[3]);
            IInventory ti = p.InventoryManager.GetOwnInventory(a[5]);
            int fs, ts;
            if (fi == null || ti == null || !int.TryParse(a[4], out fs) || !int.TryParse(a[6], out ts)) return "err\tbad-slot";
            if (fs < 0 || ts < 0 || fs >= fi.Count || ts >= ti.Count) return "err\tbad-slot";
            ItemSlot from = fi[fs], to = ti[ts];
            string what = from == null ? "" : from.StackSize + "x " + CodeOf(from);
            string res = PanelItems.Move(sapi.World, from, to, a[7], a[8]);
            if (res.StartsWith("ok"))
            {
                string line = "[AdminLink] panel moved " + what + " of " + p.PlayerName + ": " + a[3] + "[" + fs + "] -> "
                    + a[5] + "[" + ts + "] (" + res.Replace('\t', ' ') + ")";
                sapi.Logger.Audit(line);
                sapi.Logger.Notification(line);
            }
            return res;
        }

        /// <summary>
        /// Runs DoMove on throwaway inventories and reports what happened. First a plain inventory (move to an
        /// empty slot, partial merge, swap, empty source), then the very classes a player carries: bag slots
        /// with their contents, dress slots and an off-hand slot. Touches neither the world nor any player.
        /// </summary>
        string SelfTest()
        {
            Item stick = sapi.World.GetItem(new AssetLocation("game:stick"));
            Item flint = sapi.World.GetItem(new AssetLocation("game:flint"));
            Item bag = sapi.World.GetItem(new AssetLocation("game:hunterbackpack"));
            Item basket = sapi.World.GetItem(new AssetLocation("game:basket-normal-reed"));
            Item shirt = sapi.World.GetItem(new AssetLocation("game:clothes-upperbody-commoner-shirt"));
            Block torch = sapi.World.GetBlock(new AssetLocation("game:torch-basic-lit-up"));
            if (stick == null || flint == null || bag == null || basket == null || shirt == null || torch == null) return "err\tno-test-items";
            var sb = new StringBuilder("ok\t");
            System.Func<ItemSlot, ItemSlot, string> mv = (f, t) => DoMove(f, t).Replace('\t', ' ');

            var inv = new InventoryGeneric(6, "adminlinktest", "1", sapi);
            inv[0].Itemstack = new ItemStack(stick, 10);
            sb.Append("toEmpty=").Append(mv(inv[0], inv[1])).Append(" [").Append(inv[0].StackSize).Append(',').Append(inv[1].StackSize).Append("]; ");
            inv[2].Itemstack = new ItemStack(stick, stick.MaxStackSize - 4);
            sb.Append("merge=").Append(mv(inv[1], inv[2])).Append(" [").Append(inv[1].StackSize).Append(',').Append(inv[2].StackSize).Append("]; ");
            inv[3].Itemstack = new ItemStack(flint, 3);
            sb.Append("swap=").Append(mv(inv[1], inv[3])).Append(" [").Append(CodeOf(inv[1])).Append(':').Append(inv[1].StackSize)
              .Append(',').Append(CodeOf(inv[3])).Append(':').Append(inv[3].StackSize).Append("]; ");
            sb.Append("fromEmpty=").Append(mv(inv[0], inv[4])).Append("; ");

            // Bags: slots 0-3 hold the bags, the rest is their contents, stored inside the bag stacks.
            InventoryBase bp = PlayerInventory("InventoryPlayerBackpacks", "backpack");
            bp[0].Itemstack = new ItemStack(bag);
            bp[0].MarkDirty();
            sb.Append("bagSlots=").Append(bp.Count).Append("; ");
            bp[4].Itemstack = new ItemStack(stick, 10);
            bp[4].MarkDirty();
            sb.Append("inBag=").Append(mv(bp[4], bp[5])).Append(" [").Append(bp[4].StackSize).Append(',').Append(bp[5].StackSize).Append("]; ");
            sb.Append("stickToBagSlot=").Append(mv(bp[5], bp[2])).Append("; ");
            sb.Append("bagToSlot1=").Append(mv(bp[0], bp[1])).Append(" [").Append(CodeOf(bp[0])).Append(',').Append(CodeOf(bp[1]))
              .Append(" slots=").Append(bp.Count).Append(" sticks=").Append(Count(bp, "game:stick")).Append("]; ");
            bp[0].Itemstack = new ItemStack(basket);
            bp[0].MarkDirty();
            sb.Append("withBasket=").Append(bp.Count).Append("; ");
            sb.Append("fullBagIntoBag=").Append(mv(bp[1], bp[4])).Append(" [sticks=").Append(Count(bp, "game:stick")).Append("]; ");
            sb.Append("bagsSwap=").Append(mv(bp[1], bp[0])).Append(" [").Append(CodeOf(bp[0])).Append(',').Append(CodeOf(bp[1]))
              .Append(" sticks=").Append(Count(bp, "game:stick")).Append("]; ");

            // Dress slots accept only clothes of their own kind.
            InventoryBase ch = PlayerInventory("InventoryCharacter", "character");
            inv[5].Itemstack = new ItemStack(shirt);
            sb.Append("stickToHead=").Append(mv(inv[3], ch[0])).Append("; ");
            sb.Append("shirtToHead=").Append(mv(inv[5], ch[0])).Append("; ");
            sb.Append("shirtToBody=").Append(mv(inv[5], ch[2])).Append(" [").Append(CodeOf(ch[2])).Append("]; ");
            sb.Append("shirtToLegs=").Append(mv(ch[2], ch[3])).Append("; ");
            sb.Append("shirtOff=").Append(mv(ch[2], inv[5])).Append(" [").Append(CodeOf(inv[5])).Append("]; ");

            // The off-hand slot takes only what is allowed in the off hand.
            var off = new InventoryGeneric(1, "adminlinkoff", "1", sapi, (id, self) => new ItemSlotOffhand(self));
            inv[0].Itemstack = new ItemStack(torch, 3);
            sb.Append("stickToOffhand=").Append(mv(inv[3], off[0])).Append("; ");
            sb.Append("torchToOffhand=").Append(mv(inv[0], off[0])).Append(" [").Append(CodeOf(off[0])).Append(':').Append(off[0].StackSize).Append(']');
            return sb.ToString();
        }

        /// <summary>
        /// A player inventory that belongs to nobody. These classes live in the game engine assembly, which
        /// the in-game compiler does not reference, hence the lookup by name.
        /// </summary>
        InventoryBase PlayerInventory(string typeName, string className)
        {
            Type t = sapi.World.GetType().Assembly.GetType("Vintagestory.Common." + typeName, true);
            return (InventoryBase)Activator.CreateInstance(t, className, "adminlink-selftest", sapi);
        }

        static int Count(IInventory inv, string code)
        {
            int n = 0;
            for (int i = 0; i < inv.Count; i++)
            {
                if (CodeOf(inv[i]) == code) n += inv[i].StackSize;
            }
            return n;
        }
    }
}
