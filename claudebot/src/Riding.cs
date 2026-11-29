using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.Essentials;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Riding a tame mount as a player does (22.10: «ездить на приручённых ездовых оленях так же, как игрок, уметь
    /// навешивать на него снаряжение… запоминать, чей олень»). Order `ride act=look|equip|unequip|mount|to|dismount|back|claim|release`.
    ///
    /// The game's own rules, read from its code (1.22): a mount is an animal with the `rideable` behaviour (the tame elk,
    /// adults only); it carries gear in slots by category (`rideableaccessories`: bridle on the head, saddle on the middle
    /// back, saddlebags at the side, a medallion on the face…); it goes only with a saddle on (CanRide «nosaddle») and turns
    /// only with a bridle (CanTurn «nobridle»); one too young a generation is «too wild to ride», one not yet broken in throws
    /// the rider off (saddle breaks). Its owner is a player: the medallion put on it claims it (ModSystemEntityOwnership,
    /// WatchedAttributes «ownedby» {uid, name}), and then only that player may ride it or change its gear.
    ///
    /// The game lets only players sit on it (EntityRideableSeat.CanMount wants an EntityPlayer) and only a player's own
    /// client moves it (EntityBehaviorGait.Move runs on the client). A resident rides as a player in the same way:
    /// it sits on the same seat (the agent's mount without the player check, by reflection), the same gaits play
    /// (walk, trot, sprint), and the animal goes by its own pathfinder at that gait's speed — its own body, its own step
    /// and fall heights, what it can walk through and what not. Whose it is a resident cannot claim in the game's terms
    /// (no player): a player's mount may be taken unless its owner said no (claudebot-mounts.json «deny»), and the mount
    /// itself keeps who took it, from where, and where it was left (its Attributes «claudebotRide»), so the one who took
    /// it — and anyone after — knows whose it is and where it belongs. Residents' own: «claudebotOwner» (ride claim).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int RideSeeR = 48;            // as far as a mount is made out (the far view, Vision.cs)
        const double RideReach = 3.0;       // close enough to put gear on or get up
        const int RideLeg = 32;             // the mount's own way is looked for this far at a time
        const double RideMinRide = 24;      // nearer than this one walks: getting up is not worth it

        static MethodInfo agentDoMount;
        static FieldInfo attachSlotsField, gaitsField, seatCanSitField;

        // ---- what a mount is, whose, what it wears ----

        static bool IsMount(Entity e) => e is EntityAgent && !(e is EntityPlayer) && !(e is EntityPlayerBot) && e.Alive
            && e.GetBehavior<EntityBehaviorRideable>() != null;

        static string MountKind(Entity e)
        {
            string p = e.Code.Path;
            if (p.StartsWith("tameddeer-albinoelk") || p.StartsWith("deer-albinoelk")) return "albino elk";
            if (p.Contains("elk")) return "elk";
            if (p.Contains("horse")) return "horse";
            return p.Split('-')[0];
        }

        /// <summary>The player who owns it in the game's terms (the medallion), or null.</summary>
        static string GameOwner(Entity e) => e.WatchedAttributes.GetTreeAttribute("ownedby")?.GetString("name");

        /// <summary>The resident who called it its own (ride claim), or null.</summary>
        static string NpcOwner(Entity e) => e.Attributes.GetString("claudebotOwner");

        static ITreeAttribute RideMark(Entity e, bool create)
        {
            ITreeAttribute t = e.Attributes.GetTreeAttribute("claudebotRide");
            if (t == null && create)
            {
                t = new TreeAttribute();
                e.Attributes["claudebotRide"] = t;
            }
            return t;
        }

        /// <summary>Owners whose mounts residents leave alone (their word: claudebot-mounts.json {"deny": ["name", …]}).</summary>
        static HashSet<string> RideDenied()
        {
            var set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            try
            {
                string f = Path.Combine(GamePaths.DataPath, "claudebot-mounts.json");
                if (File.Exists(f) && JObject.Parse(File.ReadAllText(f))["deny"] is JArray a)
                    foreach (JToken t in a) if (t.Type == JTokenType.String) set.Add((string)t);
            }
            catch (Exception) { }
            return set;
        }

        WearableSlotConfig[] GearSlots(EntityBehaviorAttachable att)
        {
            if (attachSlotsField == null)
                attachSlotsField = typeof(EntityBehaviorAttachable).GetField("wearableSlots", BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance);
            return attachSlotsField?.GetValue(att) as WearableSlotConfig[];
        }

        static bool Attr(ItemStack s, string key) => s?.Collectible?.Attributes != null && s.Collectible.Attributes[key].AsBool(false);

        static string GearCategory(ItemStack s)
        {
            IAttachableToEntity a = s.Collectible.GetCollectibleInterface<IAttachableToEntity>();
            if (a != null) return a.GetCategoryCode(s);
            return s.Collectible.Attributes?["attachableToEntity"]["categoryCode"].AsString(null);
        }

        static string GearWord(ItemStack s)
        {
            if (Attr(s, "isSaddle")) return "saddle";
            if (Attr(s, "isBridle")) return "bridle";
            if (s.Collectible is ItemMedallion) return "medallion";
            string c = GearCategory(s);
            return c == null ? s.Collectible.Code.Path : CategoryWord(c);
        }

        /// <summary>A gear category (attachableToEntity.categoryCode) as a word: what goes on that place.</summary>
        static string CategoryWord(string c)
        {
            switch (c)
            {
                case "face": return "face ornament";
                case "sidebags": return "saddlebags";
                case "weaponfalx": return "falx";
                case "weapon1m": return "one-handed weapon";
                case "bowshort": return "short bow";
                case "bowlong": return "long bow";
                case "utilities": return "utility";
                default: return c;
            }
        }

        /// <summary>Places further back on the animal it takes up as well (a pillion over the bedroll's), as the game counts them.</summary>
        static int GearBehind(ItemStack s)
        {
            try
            {
                IAttachableToEntity a = s.Collectible.GetCollectibleInterface<IAttachableToEntity>();
                if (a != null) return a.RequiresBehindSlots;
            }
            catch (Exception) { }
            return s.Collectible.Attributes?["attachableToEntity"]["requiresBehindSlots"].AsInt(0) ?? 0;
        }

        /// <summary>Things that hold other things on the animal (saddlebags): how many places.</summary>
        static int BagPlaces(ItemStack s) => s?.Collectible?.Attributes == null ? 0 : s.Collectible.Attributes["backpack"]["quantitySlots"].AsInt(0);

        /// <summary>
        /// Why this gear does not go on that place of the animal now (null: it does), by the game's TryAttach: the place
        /// takes its category, is free, a seat on it has no one in it, the places behind it a thing needs are there and free,
        /// and nothing in front of it already reaches back over it.
        /// </summary>
        string GearPlaceWhyNot(Entity e, EntityBehaviorAttachable att, WearableSlotConfig[] cfg, int i, ItemStack stack)
        {
            string cat = GearCategory(stack);
            if (cat == null) return "it is no gear for an animal";
            if (!cfg[i].CanHold(cat)) return "the " + cfg[i].Code + " takes " + string.Join(", ", Array.ConvertAll(cfg[i].ForCategoryCodes ?? new string[0], CategoryWord));
            if (!att.Inventory[i].Empty) return "on the " + cfg[i].Code + " there is " + GearWord(att.Inventory[i].Itemstack) + " already";
            IMountableSeat seat = RiderSeat(e);
            if (seat?.Passenger != null && seat.Config != null && seat.Config.SelectionBox == cfg[i].AttachmentPointCode) return "someone sits there: " + seat.Passenger.GetName();
            int behind = GearBehind(stack);
            if (behind > 0)
            {
                if (cfg[i].BehindSlots == null || cfg[i].BehindSlots.Length < behind) return "it needs " + behind + " more places behind the " + cfg[i].Code;
                for (int k = 0; k < cfg.Length; k++)
                    if (cfg[k].Code == cfg[i].BehindSlots[0] && !att.Inventory[k].Empty) return "the " + cfg[k].Code + " behind it is taken (" + GearWord(att.Inventory[k].Itemstack) + ")";
            }
            for (int k = 0; k < cfg.Length; k++)
            {
                if (cfg[k].BehindSlots == null || Array.IndexOf(cfg[k].BehindSlots, cfg[i].Code) < 0 || att.Inventory[k].Empty) continue;
                if (GearBehind(att.Inventory[k].Itemstack) > 0) return GearWord(att.Inventory[k].Itemstack) + " on the " + cfg[k].Code + " reaches over it";
            }
            return null;
        }

        /// <summary>Every place of the animal: what it takes, what is on it (a bag: how full).</summary>
        JArray GearPlaces(Entity e)
        {
            var rows = new JArray();
            var att = e.GetBehavior<EntityBehaviorAttachable>();
            WearableSlotConfig[] cfg = att == null ? null : GearSlots(att);
            if (cfg == null) return rows;
            for (int i = 0; i < cfg.Length && i < att.Inventory.Count; i++)
            {
                var r = new JObject { ["slot"] = cfg[i].Code, ["takes"] = new JArray(cfg[i].ForCategoryCodes ?? new string[0]) };
                ItemSlot sl = att.Inventory[i];
                if (!sl.Empty)
                {
                    r["on"] = sl.Itemstack.Collectible.Code.Path;
                    r["what"] = GearWord(sl.Itemstack);
                    int places = BagPlaces(sl.Itemstack);
                    if (places > 0)
                    {
                        int used = 0;
                        foreach (ItemStack c in BagContents(sl.Itemstack)) if (c != null) used++;
                        r["bag"] = new JArray(used, places);
                    }
                }
                rows.Add(r);
            }
            return rows;
        }

        /// <summary>What of the bot's own bag goes on this animal, and where (the places free for it now).</summary>
        List<string> BagFits(Entity e)
        {
            var lines = new List<string>();
            var att = e.GetBehavior<EntityBehaviorAttachable>();
            WearableSlotConfig[] cfg = att == null ? null : GearSlots(att);
            if (cfg == null || bag == null) return lines;
            var seen = new HashSet<string>();
            for (int b = 0; b < bag.Count; b++)
            {
                if (bag[b].Empty) continue;
                ItemStack st = bag[b].Itemstack;
                string cat = GearCategory(st);
                if (cat == null || !seen.Add(st.Collectible.Code.Path)) continue;
                var free = new List<string>();
                var taken = new List<string>();
                for (int i = 0; i < cfg.Length && i < att.Inventory.Count; i++)
                {
                    if (!cfg[i].CanHold(cat)) continue;
                    if (GearPlaceWhyNot(e, att, cfg, i, st) == null) free.Add(cfg[i].Code);
                    else taken.Add(cfg[i].Code);
                }
                if (free.Count + taken.Count == 0) continue;
                lines.Add(st.Collectible.Code.Path + " (" + GearWord(st) + ") → " + (free.Count > 0 ? string.Join(" or ", free.ToArray()) : "no free place")
                    + (taken.Count > 0 ? " (taken: " + string.Join(", ", taken.ToArray()) + ")" : "")
                    + (st.Collectible is ItemMedallion ? " — a medallion makes it a player's own: its owner puts it on" : ""));
            }
            return lines;
        }

        string PlacesText(Entity e)
        {
            var sb = new StringBuilder("places on it:");
            foreach (JToken t in GearPlaces(e))
            {
                sb.Append("\n  ").Append((string)t["slot"]).Append(": ");
                sb.Append(t["on"] != null ? (string)t["what"] + " (" + (string)t["on"] + ")" + (t["bag"] is JArray b ? ", " + (int)b[0] + " of " + (int)b[1] + " places full" : "") : "free");
                var takes = new List<string>();
                foreach (JToken c in (JArray)t["takes"]) takes.Add(CategoryWord((string)c));
                sb.Append(" — takes ").Append(string.Join(", ", takes.ToArray()));
            }
            List<string> fits = BagFits(e);
            sb.Append(fits.Count == 0 ? "\nfrom my bag nothing goes on it" : "\nfrom my bag: " + string.Join("; ", fits.ToArray()));
            return sb.ToString();
        }

        // ---- saddlebags: a chest on the animal ----

        /// <summary>The things in a bag on the animal, by its places (null where empty), as CollectibleBehaviorHeldBag keeps them:
        /// its stack's attributes backpack/slots/slot-N.</summary>
        ItemStack[] BagContents(ItemStack bagStack)
        {
            int n = BagPlaces(bagStack);
            var res = new ItemStack[n];
            ITreeAttribute slots = bagStack.Attributes.GetTreeAttribute("backpack")?.GetTreeAttribute("slots");
            if (slots == null) return res;
            for (int i = 0; i < n; i++)
            {
                ItemStack st = (slots["slot-" + i] as ItemstackAttribute)?.value;
                if (st == null) continue;
                st.ResolveBlockOrItem(sapi.World);
                res[i] = st;
            }
            return res;
        }

        static void BagStore(ItemStack bagStack, ItemStack[] contents)
        {
            ITreeAttribute bp = bagStack.Attributes.GetTreeAttribute("backpack");
            if (bp == null)
            {
                bp = new TreeAttribute();
                bagStack.Attributes["backpack"] = bp;
            }
            var slots = new TreeAttribute();
            for (int i = 0; i < contents.Length; i++) slots["slot-" + i] = new ItemstackAttribute(contents[i]);
            bp["slots"] = slots;
        }

        /// <summary>Whether the bag takes this thing (its storage flags, as ItemSlotBagContent.CanHold; never another bag).</summary>
        static bool BagTakes(ItemStack bagStack, ItemStack thing)
        {
            int flags = bagStack.ItemAttributes?["backpack"]["storageFlags"].AsInt(189) ?? 189;
            return ((int)thing.Collectible.GetStorageFlags(thing) & flags) > 0 && BagPlaces(thing) == 0;
        }

        IEnumerable<object> RideBags(JObject o)
        {
            Entity e = MountToTend(o);
            string why = RideWhyNot(e, true);
            if (why != null) throw new TaskFail("mount #" + e.EntityId + ": " + why);
            var att = e.GetBehavior<EntityBehaviorAttachable>();
            int bi = -1;
            if (att != null)
                for (int i = 0; i < att.Inventory.Count; i++)
                    if (!att.Inventory[i].Empty && BagPlaces(att.Inventory[i].Itemstack) > 0) { bi = i; break; }
            if (bi < 0) throw new TaskFail("mount #" + e.EntityId + " has no saddlebags on (ride act=equip what=saddlebags)", "no_item");
            if (bot.MountedOn?.Entity != e) foreach (object s in RideWalkUp(e)) yield return s;
            ItemSlot gs = att.Inventory[bi];
            ItemStack bagStack = gs.Itemstack;
            ItemStack[] items = BagContents(bagStack);
            string put = (string)o["put"], take = (string)o["take"];
            int want = Math.Max(1, (int?)o["n"] ?? 9999);
            int moved = 0;
            string what = null;
            if (put != null)
            {
                put = put.ToLowerInvariant();
                for (int b = 0; b < bag.Count && moved < want; b++)
                {
                    if (bag[b].Empty || !(put == "all" || bag[b].Itemstack.Collectible.Code.Path.Contains(put))) continue;
                    if (!BagTakes(bagStack, bag[b].Itemstack)) { what = what ?? bag[b].Itemstack.Collectible.Code.Path + " does not go into saddlebags"; continue; }
                    // onto stacks of the same first, then into empty places, as a player drags it
                    for (int pass = 0; pass < 2 && !bag[b].Empty && moved < want; pass++)
                    {
                        for (int i = 0; i < items.Length && !bag[b].Empty && moved < want; i++)
                        {
                            ItemStack src = bag[b].Itemstack;
                            if (pass == 0 && (items[i] == null || !items[i].Equals(sapi.World, src, GlobalConstants.IgnoredStackAttributes))) continue;
                            if (pass == 1 && items[i] != null) continue;
                            int room = pass == 0 ? items[i].Collectible.MaxStackSize - items[i].StackSize : src.Collectible.MaxStackSize;
                            int k = Math.Min(Math.Min(room, src.StackSize), want - moved);
                            if (k <= 0) continue;
                            if (items[i] == null) { items[i] = src.Clone(); items[i].StackSize = k; }
                            else items[i].StackSize += k;
                            src.StackSize -= k;
                            moved += k;
                            what = src.Collectible.Code.Path;
                            if (src.StackSize <= 0) bag[b].Itemstack = null;
                            bag[b].MarkDirty();
                        }
                    }
                }
            }
            else if (take != null)
            {
                take = take.ToLowerInvariant();
                for (int i = 0; i < items.Length && moved < want; i++)
                {
                    if (items[i] == null || !(take == "all" || items[i].Collectible.Code.Path.Contains(take))) continue;
                    int k = Math.Min(items[i].StackSize, want - moved);
                    ItemStack part = items[i].Clone();
                    part.StackSize = k;
                    ItemStack rest = PutInBag(part);
                    int got = k - (rest == null ? 0 : rest.StackSize);
                    if (got <= 0) { what = "my bag is full"; break; }
                    items[i].StackSize -= got;
                    moved += got;
                    what = items[i].Collectible.Code.Path;
                    if (items[i].StackSize <= 0) items[i] = null;
                }
            }
            if (moved > 0)
            {
                BagStore(bagStack, items);
                gs.MarkDirty();
                att.storeInv();
                SaveBag();
                yield return 0.4;
            }
            var list = new List<string>();
            int used = 0;
            foreach (ItemStack st in items)
            {
                if (st == null) continue;
                used++;
                list.Add(st.Collectible.Code.Path + " x" + st.StackSize);
            }
            string head = put != null ? (moved > 0 ? "put " + moved + " (" + what + ") into" : "put nothing into" + (what != null ? " (" + what + ")" : ""))
                : take != null ? (moved > 0 ? "took " + moved + " (" + what + ") out of" : "took nothing out of" + (what != null ? " (" + what + ")" : ""))
                : "looked into";
            RideReport(new List<JObject> { MountRow(e, e.ServerPos.DistanceTo(bot.ServerPos.XYZ)) });
            string text = head + " the saddlebags (" + bagStack.Collectible.Code.Path + ") on mount #" + e.EntityId + ": " + used + " of " + items.Length + " places full"
                + (list.Count > 0 ? " — " + string.Join(", ", list.ToArray()) : "");
            if ((put != null || take != null) && moved == 0) throw new TaskFail(text, "no_item");
            job.Status = text;
        }

        // ---- what goes where: the game's own catalogue ----

        static Dictionary<string, List<string>> gearCatalog;

        /// <summary>Every thing of the game (and its mods) that goes on an animal, by category (attachableToEntity).</summary>
        Dictionary<string, List<string>> GearCatalog()
        {
            if (gearCatalog != null) return gearCatalog;
            var cat = new Dictionary<string, List<string>>();
            object all = typeof(IWorldAccessor).GetProperty("Collectibles")?.GetValue(sapi.World);
            if (all is System.Collections.IEnumerable list)
            {
                foreach (object o in list)
                {
                    var c = o as CollectibleObject;
                    if (c == null || c.Code == null) continue;
                    string code = null;
                    try
                    {
                        IAttachableToEntity a = c.GetCollectibleInterface<IAttachableToEntity>();
                        code = a != null ? a.GetCategoryCode(new ItemStack(c)) : c.Attributes?["attachableToEntity"]["categoryCode"].AsString(null);
                    }
                    catch (Exception) { }
                    if (code == null) continue;
                    List<string> l;
                    if (!cat.TryGetValue(code, out l)) cat[code] = l = new List<string>();
                    l.Add(c.Code.Path);
                }
            }
            return gearCatalog = cat;
        }

        /// <summary>What each place of the animal takes, with the game's things of those kinds (a few of each).</summary>
        IEnumerable<object> RideGearCatalog(JObject o)
        {
            Entity e = null;
            if (o["mount"] != null) e = MountOf(o, false);
            else foreach (Entity m in MountsInSight(RideSeeR)) { e = m; break; }
            if (e == null) throw new TaskFail("no mount in sight to look over (ride act=look)", "not_found");
            var att = e.GetBehavior<EntityBehaviorAttachable>();
            WearableSlotConfig[] cfg = att == null ? null : GearSlots(att);
            if (cfg == null) throw new TaskFail("mount #" + e.EntityId + " takes no gear");
            Dictionary<string, List<string>> catalog = GearCatalog();
            var sb = new StringBuilder("what goes on a " + MountKind(e) + " (" + e.Code.Path + "), place by place:");
            foreach (WearableSlotConfig c in cfg)
            {
                sb.Append("\n").Append(c.Code).Append(":");
                foreach (string k in c.ForCategoryCodes ?? new string[0])
                {
                    List<string> things;
                    catalog.TryGetValue(k, out things);
                    sb.Append(" ").Append(CategoryWord(k)).Append(" [");
                    if (things == null || things.Count == 0) sb.Append("nothing in this game");
                    else
                    {
                        var shown = new List<string>();
                        foreach (string t in things)
                        {
                            string stem = t.Split('-')[0];
                            if (!shown.Exists(x => x.Split('-')[0] == stem) && shown.Count < 6) shown.Add(t);
                        }
                        sb.Append(string.Join(", ", shown.ToArray())).Append(things.Count > shown.Count ? ", … " + things.Count + " in all" : "");
                    }
                    sb.Append("]");
                }
            }
            job.Status = sb.ToString();
            yield break;
        }

        bool HasGear(Entity e, string key)
        {
            var att = e.GetBehavior<EntityBehaviorAttachable>();
            if (att == null) return false;
            foreach (ItemSlot sl in att.Inventory) if (!sl.Empty && Attr(sl.Itemstack, key)) return true;
            return false;
        }

        IMountableSeat RiderSeat(Entity e)
        {
            var seats = e.GetBehavior<EntityBehaviorSeatable>()?.Seats;
            if (seats == null) return null;
            foreach (IMountableSeat s in seats) if (s.Config != null && s.Config.Controllable) return s;
            return seats.Length > 0 ? seats[0] : null;
        }

        /// <summary>Whether this resident may get up on it and ride, by the game's rules and the owners' word; why not.</summary>
        string RideWhyNot(Entity e, bool forGear = false)
        {
            if (!IsMount(e)) return "it is no mount (or not alive)";
            var r = e.GetBehavior<EntityBehaviorRideable>();
            if (e.WatchedAttributes.GetInt("generation", 0) < r.MinGeneration)
                return "too wild to ride (generation " + e.WatchedAttributes.GetInt("generation", 0) + ", the game wants " + r.MinGeneration + ")";
            if (r.RemainingSaddleBreaks > 0)
                return "not broken in yet: it throws a rider off, " + r.RemainingSaddleBreaks + " more saddle breaks (a player breaks it in)";
            string owner = GameOwner(e);
            if (owner != null && RideDenied().Contains(owner)) return "it is " + owner + "'s, and " + owner + " said no to residents taking it";
            string npc = NpcOwner(e);
            if (npc != null && RideDenied().Contains(npc)) return "it is " + npc + "'s, and " + npc + " said no to others taking it";
            if (forGear) return null;
            IMountableSeat seat = RiderSeat(e);
            if (seat == null) return "it has no seat";
            if (seat.Passenger != null && seat.Passenger != bot) return "someone rides it: " + seat.Passenger.GetName();
            // Tied to a post or a fence: untied first, as a player does (e441); led by someone on the rope: theirs to let go.
            string rope = RopeWhyNot(e);
            if (rope != null) return rope;
            string sit = CanSitWhyNot(e);
            if (sit != null) return sit;
            return null;
        }

        // ---- the rope: untied as a player unties it, tied back where it was (e441) ----

        static ClothManager clothManager;

        ClothSystem RopeOf(Entity e)
        {
            int[] ids = (e.WatchedAttributes["clothIds"] as IntArrayAttribute)?.value;
            if (ids == null || ids.Length == 0) return null;
            if (clothManager == null) clothManager = sapi.ModLoader.GetModSystem<ClothManager>();
            return clothManager?.GetClothSystem(ids[0]);
        }

        /// <summary>The post (fence, rope-tie block) the rope's other end is tied to, or null.</summary>
        static BlockPos RopePost(ClothSystem sys)
        {
            if (sys == null) return null;
            foreach (ClothPoint p in sys.Ends) if (p.PinnedToBlockPos != null) return p.PinnedToBlockPos.Copy();
            return null;
        }

        /// <summary>Who holds the rope's other end (a player or a resident leading it), or null.</summary>
        static Entity RopeHolder(ClothSystem sys, Entity animal)
        {
            if (sys == null) return null;
            foreach (ClothPoint p in sys.Ends)
                if (p.PinnedToEntity != null && p.PinnedToEntity.EntityId != animal.EntityId && !(p.PinnedToEntity is EntityItem)) return p.PinnedToEntity;
            return null;
        }

        /// <summary>Why the rope keeps it from being ridden (null: no rope, or one this resident unties — tied to a post).</summary>
        string RopeWhyNot(Entity e)
        {
            if (!e.WatchedAttributes.HasAttribute("clothIds")) return null;
            ClothSystem sys = RopeOf(e);
            if (sys == null) return null;
            Entity holder = RopeHolder(sys, e);
            if (holder != null && holder != bot) return holder.GetName() + " leads it on a rope";
            return null;
        }

        static bool RopeTieBlock(Block b) => b != null && b.HasBehavior<BlockBehaviorRopeTieable>();

        /// <summary>
        /// Off the rope as a player takes it off: to the post first (the rope off it into the hand), then to the animal (off
        /// its neck: the rope a plain one again, into the bag). The post is remembered on the animal (claudebotRide.tiedAt)
        /// to be tied back to it. A rope with nothing at its other end comes off the animal alone.
        /// </summary>
        IEnumerable<object> UntieMount(Entity e)
        {
            ClothSystem sys = RopeOf(e);
            if (sys == null) yield break;
            Entity holder = RopeHolder(sys, e);
            if (holder != null && holder != bot) throw new TaskFail(holder.GetName() + " leads mount #" + e.EntityId + " on a rope: theirs to let go");
            BlockPos post = RopePost(sys);
            if (post != null && Center(post).DistanceTo(bot.ServerPos.XYZ) > RideReach + 0.5)
            {
                string why = null;
                IEnumerator<object> walk = WalkTo(Center(post), RideReach - 0.5).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        why = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                if (why != null && Center(post).DistanceTo(bot.ServerPos.XYZ) > RideReach + 1) throw new TaskFail("could not get to the post mount #" + e.EntityId + " is tied to at " + P(post) + ": " + why);
            }
            if (post != null)
            {
                FaceTowards(Center(post));
                yield return 0.4;
            }
            foreach (object s in RideWalkUp(e)) yield return s;
            sys = RopeOf(e);
            if (sys == null) yield break;
            e.GetBehavior<EntityBehaviorRopeTieable>()?.Detach(sys);
            sys.WalkPoints(p => p.UnPin());
            clothManager.UnregisterCloth(sys.ClothId);
            // the rope a player takes off a post is in the hand after: a rope of the bot's own
            Item rope = sapi.World.GetItem(new AssetLocation("rope"));
            if (rope != null && post != null)
            {
                ItemStack rest = PutInBag(new ItemStack(rope, 1));
                if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ);
            }
            ITreeAttribute mark = RideMark(e, true);
            if (post != null) mark["tiedAt"] = new IntArrayAttribute(new[] { post.X, post.Y, post.Z });
            Progress("untied mount #" + e.EntityId + (post != null ? " from the " + sapi.World.BlockAccessor.GetBlock(post).Code.Path + " at " + P(post) + " (the rope in my bag)" : ""));
            yield return 0.4;
        }

        /// <summary>
        /// Tied to a post as a player ties it (the rope from the bag onto the animal, its other end onto the post): the post
        /// named (pos), else the one it was taken from when that is near, else the nearest rope-tie block (a fence, a post)
        /// within 5 m of it. Why not, or null when tied.
        /// </summary>
        IEnumerable<object> TieMount(Entity e, BlockPos post, string[] why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (e.WatchedAttributes.HasAttribute("clothIds")) yield break;
            int ri = BagFind(s => s.Collectible is ItemRope && s.Attributes.GetInt("clothId", 0) == 0);
            if (ri < 0) { why[0] = "no rope in my bag to tie it with"; yield break; }
            if (post == null || !RopeTieBlock(ba.GetBlock(post)) || Center(post).DistanceTo(e.ServerPos.XYZ) > 6)
            {
                post = null;
                var at = e.ServerPos.AsBlockPos;
                double best = 99;
                for (int dx = -5; dx <= 5; dx++)
                    for (int dy = -1; dy <= 2; dy++)
                        for (int dz = -5; dz <= 5; dz++)
                        {
                            var c = at.AddCopy(dx, dy, dz);
                            if (!RopeTieBlock(ba.GetBlock(c))) continue;
                            double d = Center(c).DistanceTo(e.ServerPos.XYZ);
                            if (d < best) { best = d; post = c; }
                        }
            }
            if (post == null) { why[0] = "no post or fence within 5 m of it to tie it to"; yield break; }
            foreach (object s in RideWalkUp(e)) yield return s;
            if (Center(post).DistanceTo(bot.ServerPos.XYZ) > RideReach + 1.5)
            {
                foreach (object s in WalkTo(Center(post), RideReach - 0.5)) yield return s;
            }
            FaceTowards(Center(post));
            yield return 0.3;
            if (e.WatchedAttributes.HasAttribute("clothIds")) yield break;
            ri = BagFind(s => s.Collectible is ItemRope && s.Attributes.GetInt("clothId", 0) == 0);
            if (ri < 0) { why[0] = "the rope left my bag"; yield break; }
            if (clothManager == null) clothManager = sapi.ModLoader.GetModSystem<ClothManager>();
            var tie = e.GetBehavior<EntityBehaviorRopeTieable>();
            if (clothManager == null || tie == null) { why[0] = "the game ties no rope to it"; yield break; }
            ClothSystem sys = ClothSystem.CreateRope(sapi, clothManager, Center(post), e.ServerPos.XYZ.Add(0, 0.5, 0), null);
            sys.FirstPoint.PinTo(post, new Vec3f(0.5f, 0.5f, 0.5f));
            clothManager.RegisterCloth(sys);
            tie.Attach(sys, sys.LastPoint);
            bag[ri].TakeOut(1);
            bag[ri].MarkDirty();
            SaveBag();
            RideMark(e, true)["tiedAt"] = new IntArrayAttribute(new[] { post.X, post.Y, post.Z });
            Progress("tied mount #" + e.EntityId + " to the " + ba.GetBlock(post).Code.Path + " at " + P(post));
            yield return 0.4;
        }

        IEnumerable<object> RideTieSkill(JObject o, bool tie)
        {
            Entity e = MountToTend(o);
            string why = RideWhyNot(e, true);
            if (why != null) throw new TaskFail("mount #" + e.EntityId + ": " + why);
            if (bot.MountedOn?.Entity == e) GetDown(e, true);
            if (!tie)
            {
                if (!e.WatchedAttributes.HasAttribute("clothIds")) { job.Status = "mount #" + e.EntityId + " is on no rope"; yield break; }
                foreach (object s in UntieMount(e)) yield return s;
                job.Status = "untied mount #" + e.EntityId + "; it stands at " + P(e.ServerPos.XYZ);
                yield break;
            }
            BlockPos post = null;
            if (o["pos"] != null || o["x"] != null) post = TargetOf(o).AsBlockPos;
            else if ((RideMark(e, false)?["tiedAt"] as IntArrayAttribute)?.value is int[] t && t.Length == 3) post = new BlockPos(t[0], t[1], t[2], 0);
            var no = new string[1];
            foreach (object s in TieMount(e, post, no)) yield return s;
            if (no[0] != null) throw new TaskFail("could not tie mount #" + e.EntityId + ": " + no[0], no[0].StartsWith("no rope") ? "no_item" : null);
            job.Status = "tied mount #" + e.EntityId + " at " + P(e.ServerPos.XYZ);
        }

        /// <summary>The game's own checks before sitting on it (EntityBehaviorSeatable.CanSit: a mortally wounded one).</summary>
        string CanSitWhyNot(Entity e)
        {
            var st = e.GetBehavior<EntityBehaviorSeatable>();
            if (st == null) return null;
            if (seatCanSitField == null) seatCanSitField = typeof(EntityBehaviorSeatable).GetField("CanSit", BindingFlags.NonPublic | BindingFlags.Instance);
            var d = seatCanSitField?.GetValue(st) as Delegate;
            if (d == null) return null;
            foreach (Delegate one in d.GetInvocationList())
            {
                object[] args = { bot, null };
                try
                {
                    if (one.DynamicInvoke(args) is bool ok && !ok) return "the game will not let anyone sit on it now (" + (args[1] ?? "?") + ")";
                }
                catch (Exception) { }
            }
            return null;
        }

        /// <summary>One mount as a player sees it close up (its info text), and as the residents remember it.</summary>
        JObject MountRow(Entity e, double d)
        {
            var row = new JObject
            {
                ["id"] = e.EntityId,
                ["code"] = e.Code.Path,
                ["kind"] = MountKind(e),
                ["pos"] = new JArray(Math.Round(e.ServerPos.X, 1), Math.Round(e.ServerPos.Y, 1), Math.Round(e.ServerPos.Z, 1)),
                ["d"] = Math.Round(d, 1),
                ["gen"] = e.WatchedAttributes.GetInt("generation", 0),
            };
            string tag = e.GetBehavior<EntityBehaviorNameTag>()?.DisplayName;
            if (!string.IsNullOrEmpty(tag)) row["name"] = tag;
            if (GameOwner(e) != null) row["owner"] = GameOwner(e);
            if (NpcOwner(e) != null) row["npcOwner"] = NpcOwner(e);
            var hb = e.GetBehavior<EntityBehaviorHealth>();
            if (hb != null) row["health"] = new JArray(Math.Round(hb.Health, 1), Math.Round(hb.MaxHealth, 1));
            double last = e.WatchedAttributes.GetDouble("lastMealEatenTotalHours", -9999);
            if (last > 0) row["ateDaysAgo"] = Math.Round((sapi.World.Calendar.TotalHours - last) / sapi.World.Calendar.HoursPerDay, 1);
            var gear = new JArray();
            var att = e.GetBehavior<EntityBehaviorAttachable>();
            WearableSlotConfig[] cfg = att == null ? null : GearSlots(att);
            if (att != null)
            {
                int i = 0;
                foreach (ItemSlot sl in att.Inventory)
                {
                    if (!sl.Empty)
                    {
                        var g = new JObject { ["slot"] = cfg != null && i < cfg.Length ? cfg[i].Code : i.ToString(), ["code"] = sl.Itemstack.Collectible.Code.Path, ["what"] = GearWord(sl.Itemstack) };
                        string scheme = sl.Itemstack.ItemAttributes?["controlScheme"].AsString(null);
                        if (scheme != null) g["controls"] = scheme;
                        gear.Add(g);
                    }
                    i++;
                }
            }
            row["gear"] = gear;
            row["places"] = GearPlaces(e);
            IMountableSeat seat = RiderSeat(e);
            if (seat?.Passenger != null) row["rider"] = seat.Passenger.GetName();
            if (e.WatchedAttributes.HasAttribute("clothIds"))
            {
                row["roped"] = true;
                ClothSystem rope = RopeOf(e);
                BlockPos post = RopePost(rope);
                Entity holder = RopeHolder(rope, e);
                if (holder != null) row["ledBy"] = holder.GetName();
                else if (post != null)
                {
                    row["tiedTo"] = new JArray(post.X, post.Y, post.Z);
                    row["tiedToBlock"] = sapi.World.BlockAccessor.GetBlock(post).Code.Path;
                }
            }
            var r = e.GetBehavior<EntityBehaviorRideable>();
            if (r.RemainingSaddleBreaks > 0) row["saddleBreaks"] = r.RemainingSaddleBreaks;
            ITreeAttribute mark = RideMark(e, false);
            if (mark != null)
            {
                foreach (string k in new[] { "takenBy", "leftBy", "returnedBy" })
                    if (mark.HasAttribute(k)) row[k] = mark.GetString(k);
                foreach (string k in new[] { "takenFrom", "leftAt" })
                {
                    double[] v = (mark[k] as DoubleArrayAttribute)?.value;
                    if (v != null && v.Length == 3) row[k] = new JArray(Math.Round(v[0], 1), Math.Round(v[1], 1), Math.Round(v[2], 1));
                }
                foreach (string k in new[] { "takenHours", "leftHours", "returnedHours" })
                    if (mark.HasAttribute(k)) row[k.Replace("Hours", "HoursAgo")] = Math.Round(sapi.World.Calendar.TotalHours - mark.GetDouble(k), 1);
            }
            string why = RideWhyNot(e);
            bool saddle = HasGear(e, "isSaddle"), bridle = HasGear(e, "isBridle");
            if (why == null && !saddle) why = "no saddle on it (the game lets no one ride without one)";
            else if (why == null && !bridle) why = "no bridle on it: it goes but does not turn";
            row["canRide"] = why == null;
            if (why != null) row["whyNot"] = why;
            return row;
        }

        string MountLine(JObject r)
        {
            var sb = new StringBuilder("#").Append((long)r["id"]).Append(' ').Append((string)r["kind"]);
            if (r["name"] != null) sb.Append(" «").Append((string)r["name"]).Append('»');
            sb.Append(" (").Append((string)r["code"]).Append(") ").Append(N((double)r["d"])).Append(" m at ");
            var p = (JArray)r["pos"];
            sb.Append(N((double)p[0])).Append(' ').Append(N((double)p[1])).Append(' ').Append(N((double)p[2]));
            sb.Append(": ").Append(r["owner"] != null ? "owner " + (string)r["owner"] + " (by its medallion)" : r["npcOwner"] != null ? (string)r["npcOwner"] + "'s (a resident's)" : "no owner");
            var gear = (JArray)r["gear"];
            sb.Append("; gear: ");
            if (gear.Count == 0) sb.Append("none");
            else
            {
                for (int i = 0; i < gear.Count; i++)
                {
                    if (i > 0) sb.Append(", ");
                    sb.Append((string)gear[i]["what"]);
                    if (gear[i]["controls"] != null) sb.Append(" (").Append((string)gear[i]["controls"] == "Press" ? "press to change gait" : "hold to go").Append(')');
                }
            }
            if (r["health"] is JArray h) sb.Append("; health ").Append(N((double)h[0])).Append('/').Append(N((double)h[1]));
            sb.Append("; generation ").Append((int)r["gen"]);
            if (r["ateDaysAgo"] != null) sb.Append("; last meal ").Append(N((double)r["ateDaysAgo"])).Append(" days ago");
            if (r["rider"] != null) sb.Append("; ridden by ").Append((string)r["rider"]);
            if (r["ledBy"] != null) sb.Append("; ").Append((string)r["ledBy"]).Append(" leads it on a rope");
            else if (r["tiedTo"] is JArray tt) sb.Append("; tied to the ").Append((string)r["tiedToBlock"]).Append(" at ").Append((int)tt[0]).Append(' ').Append((int)tt[1]).Append(' ').Append((int)tt[2]).Append(" (I untie it to ride: the rope into my bag)");
            else if (r["roped"] != null) sb.Append("; on a rope");
            if (r["takenBy"] != null)
            {
                sb.Append("; taken by ").Append((string)r["takenBy"]);
                if (r["takenFrom"] is JArray tf) sb.Append(" from ").Append(N((double)tf[0])).Append(' ').Append(N((double)tf[1])).Append(' ').Append(N((double)tf[2]));
                if (r["takenHoursAgo"] != null) sb.Append(", ").Append(N((double)r["takenHoursAgo"])).Append(" h ago");
            }
            if (r["leftBy"] != null) sb.Append("; left here by ").Append((string)r["leftBy"]).Append(r["leftHoursAgo"] != null ? " " + N((double)r["leftHoursAgo"]) + " h ago" : "");
            if (r["returnedBy"] != null) sb.Append("; brought back by ").Append((string)r["returnedBy"]);
            sb.Append((bool)r["canRide"] ? "; I can ride it" : "; I cannot ride it: " + (string)r["whyNot"]);
            return sb.ToString();
        }

        /// <summary>The mounts round about this resident can see (the far view over the surface, the air round it).</summary>
        List<Entity> MountsInSight(int r)
        {
            Sight s = LookRound();
            var found = new List<Entity>();
            foreach (Entity e in sapi.World.GetEntitiesAround(s.Eye, r, Math.Max(8, r / 2), en => IsMount(en)))
            {
                var c = e.ServerPos.AsBlockPos;
                bool seen = s.Near.Contains(VKey(c.X, c.Y, c.Z)) || s.Near.Contains(VKey(c.X, c.Y + 1, c.Z)) || e.ServerPos.DistanceTo(s.Eye) <= 3 || FarSeen(s, e);
                if (seen) found.Add(e);
            }
            found.Sort((a, b) => a.ServerPos.DistanceTo(s.Eye).CompareTo(b.ServerPos.DistanceTo(s.Eye)));
            return found;
        }

        /// <summary>The mount the order names (id=), the one it rides now, or the nearest it sees that it may ride.</summary>
        Entity MountOf(JObject o, bool anyNear = true)
        {
            long id = 0;
            if (o["mount"] != null) long.TryParse(((string)o["mount"]).TrimStart('#'), out id);
            if (id > 0)
            {
                Entity e = sapi.World.GetEntityById(id);
                if (e == null || !e.Alive) throw new TaskFail("no mount #" + id + " in the world near me (gone, dead, or its land not loaded): go where it was left and look (ride act=look)", "not_found");
                if (!IsMount(e)) throw new TaskFail("#" + id + " is no mount: " + e.Code.Path);
                if (HorizDist(e.ServerPos.XYZ, bot.ServerPos.XYZ) > 160)
                    throw new TaskFail("mount #" + id + " is " + (int)HorizDist(e.ServerPos.XYZ, bot.ServerPos.XYZ) + " m away at " + P(e.ServerPos.XYZ) + ": go there first", "far");
                return e;
            }
            if (bot.MountedOn?.Entity != null && IsMount(bot.MountedOn.Entity)) return bot.MountedOn.Entity;
            if (!anyNear) throw new TaskFail("which mount? mount=<its number> (ride act=look shows them)");
            foreach (Entity e in MountsInSight(RideSeeR))
                if (RideWhyNot(e) == null && HasGear(e, "isSaddle") && HasGear(e, "isBridle")) return e;
            throw new TaskFail("no mount in sight I may ride (saddled and bridled): ride act=look says what there is", "not_found");
        }

        /// <summary>For its gear and its bags: the one named, the one it sits on, else the nearest mount in sight of any kit.</summary>
        Entity MountToTend(JObject o)
        {
            if (o["mount"] != null || bot.MountedOn?.Entity != null && IsMount(bot.MountedOn.Entity)) return MountOf(o, false);
            foreach (Entity e in MountsInSight(RideSeeR)) return e;
            throw new TaskFail("no mount in sight (ride act=look; one left elsewhere — go there first)", "not_found");
        }

        void RideReport(List<JObject> rows)
        {
            var e = Ev("mounts");
            e["by"] = botName;
            e["at"] = new JArray(Math.Round(bot.ServerPos.X, 1), Math.Round(bot.ServerPos.Y, 1), Math.Round(bot.ServerPos.Z, 1));
            e["rows"] = new JArray(rows.ToArray());
            if (job != null) e["job"] = job.Id;
            Emit(e);
        }

        // ---- the order ----

        IEnumerable<object> RideSkill(JObject o)
        {
            string act = ((string)o["act"] ?? (o["x"] != null || o["pos"] != null || o["player"] != null ? "to" : "look")).ToLowerInvariant();
            switch (act)
            {
                case "look":
                case "осмотр":
                    return RideLook(o);
                case "equip":
                case "надеть":
                    return RideEquip(o);
                case "unequip":
                case "снять":
                    return RideUnequip(o);
                case "mount":
                case "сесть":
                    return RideMountOnly(o);
                case "dismount":
                case "слезть":
                case "leave":
                case "оставить":
                    return RideDismountSkill(o);
                case "to":
                case "goto":
                case "ехать":
                    return RideTo(o);
                case "back":
                case "вернуть":
                    return RideBack(o);
                case "claim":
                case "release":
                    return RideClaim(o, act == "claim");
                case "bags":
                case "сумки":
                    return RideBags(o);
                case "untie":
                case "отвязать":
                    return RideTieSkill(o, false);
                case "tie":
                case "привязать":
                    return RideTieSkill(o, true);
                case "kit":
                case "снаряжение":
                    return RideGearCatalog(o);
                case "debugowner":
                    // Testing only (claudebot-debug.txt): a player's ownership as the medallion writes it, with no player.
                    if (!File.Exists(Path.Combine(GamePaths.DataPath, "claudebot-debug.txt"))) throw new TaskFail("debug orders are off on this server");
                    return RideDebugOwner(o);
            }
            throw new TaskFail("ride act=look|equip|unequip|bags|kit|mount|to|dismount|back|claim|release [mount=<number>] [what=saddle|bridle|…] [slot=] [put=|take= n=] [x= y= z=]");
        }

        IEnumerable<object> RideLook(JObject o)
        {
            int r = Math.Max(4, Math.Min(RideSeeR, (int?)o["r"] ?? RideSeeR));
            // A place to look at (where one was left): walked to first, as a player goes there.
            if (o["x"] != null || o["pos"] != null)
            {
                Vec3d there = TargetOf(o);
                if (HorizDist(bot.ServerPos.XYZ, there) > 12) foreach (object st in WalkNear(there, "the place")) yield return st;
            }
            var rows = new List<JObject>();
            var lines = new StringBuilder();
            long asked = 0;
            if (o["mount"] != null) long.TryParse(((string)o["mount"]).TrimStart('#'), out asked);
            bool closeShown = false;
            foreach (Entity e in MountsInSight(r))
            {
                JObject row = MountRow(e, e.ServerPos.DistanceTo(bot.ServerPos.XYZ));
                rows.Add(row);
                lines.Append(MountLine(row)).Append('\n');
                // Close up (the one asked for, else the nearest within a few steps): every place on it, as a player sees the
                // attachment points, and what of the bag goes where.
                if (!closeShown && (asked == e.EntityId || asked == 0 && e.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= 8))
                {
                    closeShown = true;
                    lines.Append(PlacesText(e)).Append('\n');
                }
            }
            RideReport(rows);
            job.Status = rows.Count == 0 ? "no mounts in sight within " + r + " m (tame elk with a saddle are ridden; wild ones are not)"
                : rows.Count + " mount" + (rows.Count == 1 ? "" : "s") + " in sight:\n" + lines.ToString().TrimEnd();
        }

        /// <summary>Up to the mount, close enough to reach it (it may wander off a little meanwhile).</summary>
        IEnumerable<object> RideWalkUp(Entity e)
        {
            for (int i = 0; i < 4 && HorizDist(bot.ServerPos.XYZ, e.ServerPos.XYZ) > RideReach; i++)
            {
                string why = null;
                IEnumerator<object> walk = WalkTo(e.ServerPos.XYZ, RideReach - 0.8).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        why = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                if (why != null && HorizDist(bot.ServerPos.XYZ, e.ServerPos.XYZ) > RideReach) throw new TaskFail("could not get to mount #" + e.EntityId + " at " + P(e.ServerPos.XYZ) + ": " + why);
            }
            if (HorizDist(bot.ServerPos.XYZ, e.ServerPos.XYZ) > RideReach) throw new TaskFail("mount #" + e.EntityId + " keeps away from me (at " + P(e.ServerPos.XYZ) + ")");
            FaceTowards(e.ServerPos.XYZ.Add(0, 1, 0));
            yield return 0.3;
        }

        // Words for gear (Russian stems, English) → its categories (attachableToEntity.categoryCode).
        static readonly string[][] GearStems =
        {
            new[] { "bridle", "узд", "bridle" }, new[] { "saddle", "седл", "saddle" }, new[] { "saddlebags", "сум", "sidebags" },
            new[] { "saddlebags", "перемёт", "sidebags" }, new[] { "saddlebags", "перемет", "sidebags" }, new[] { "blanket", "попон", "blanket" },
            new[] { "lantern", "фонар", "lantern" }, new[] { "bedroll", "скатк", "bedroll" }, new[] { "bedroll", "спальн", "bedroll" },
            new[] { "pillion", "пилион", "pillion" }, new[] { "pillion", "второе", "pillion" }, new[] { "pot", "котел", "pot" },
            new[] { "pot", "котёл", "pot" }, new[] { "pot", "горш", "pot" }, new[] { "falx", "фалькс", "weaponfalx" },
            new[] { "falx", "фалх", "weaponfalx" }, new[] { "weapon", "оруж", "weapon1m" }, new[] { "weapon", "меч", "weapon1m" },
            new[] { "bow", "лук", "bowshort bowlong" }, new[] { "gear", "шестер", "gear" }, new[] { "face", "украш", "face" },
            new[] { "medallion", "медал", "face" },
        };

        /// <summary>Whether a thing is the gear the words name: by its kind (saddle, bridle…), category, place, or code.</summary>
        static bool GearIs(ItemStack s, string what)
        {
            what = (what ?? "").ToLowerInvariant();
            string cat = GearCategory(s);
            if (cat == null) return false;
            if (what.Length == 0) return true;
            if (what == "saddle" || what.StartsWith("седл")) return Attr(s, "isSaddle");
            if (what == "bridle" || what.StartsWith("узд")) return Attr(s, "isBridle");
            foreach (string[] g in GearStems)
                if (what == g[0] || what.StartsWith(g[1])) return Array.IndexOf(g[2].Split(' '), cat) >= 0;
            return cat == what || CategoryWord(cat) == what || s.Collectible.Code.Path.Contains(what);
        }

        int BagGear(string what)
        {
            if (string.IsNullOrEmpty(what)) return BagFind(s => GearCategory(s) != null && (Attr(s, "isSaddle") || Attr(s, "isBridle") || s.Collectible.Code.Path.StartsWith("hoovedwearables")));
            return BagFind(s => GearIs(s, what));
        }

        IEnumerable<object> RideEquip(JObject o)
        {
            string what = (string)o["what"] ?? "";
            Entity e = MountToTend(o);
            int bi = BagGear(what);
            if (bi < 0) throw new TaskFail("no " + (what.Length > 0 ? what : "mount gear") + " in my bag that goes on an animal (ride act=look close by says what of my bag goes where; ride act=kit — what the game puts on it)", "no_item");
            string why = RideWhyNot(e, true);
            if (why != null) throw new TaskFail("mount #" + e.EntityId + ": " + why);
            foreach (object s in RideWalkUp(e)) yield return s;
            ItemSlot from = bag[bi];
            if (from.Empty) throw new TaskFail("the gear left my bag on the way", "no_item");
            ItemStack stack = from.Itemstack;
            if (stack.Collectible is ItemMedallion)
                throw new TaskFail("a medallion makes the animal its wearer's player's own (the game's ownership): its owner puts it on, not I");
            var att = e.GetBehavior<EntityBehaviorAttachable>();
            WearableSlotConfig[] cfg = att == null ? null : GearSlots(att);
            if (att == null || cfg == null) throw new TaskFail("mount #" + e.EntityId + " takes no gear");
            IAttachableToEntity ia = stack.Collectible.GetCollectibleInterface<IAttachableToEntity>();
            if (ia != null && !ia.IsAttachable(e, stack)) throw new TaskFail(stack.Collectible.Code.Path + " does not go on a " + MountKind(e));
            string cat = GearCategory(stack);
            if (cat == null) throw new TaskFail(stack.Collectible.Code.Path + " is no mount gear");
            // The place: the one named (slot=, as a player clicks that attachment point), else the first that takes it now.
            string want = ((string)o["slot"] ?? "").ToLowerInvariant();
            int slot = -1;
            var whyNot = new List<string>();
            for (int i = 0; i < cfg.Length && i < att.Inventory.Count; i++)
            {
                if (want.Length > 0 && cfg[i].Code.ToLowerInvariant() != want) continue;
                if (want.Length == 0 && !cfg[i].CanHold(cat)) continue;
                string no = GearPlaceWhyNot(e, att, cfg, i, stack);
                if (no == null) { slot = i; break; }
                whyNot.Add(no);
            }
            if (slot < 0)
            {
                if (want.Length > 0 && whyNot.Count == 0)
                    throw new TaskFail("a " + MountKind(e) + " has no place «" + want + "»: its places — " + string.Join(", ", Array.ConvertAll(cfg, c => c.Code)));
                throw new TaskFail(whyNot.Count > 0 ? stack.Collectible.Code.Path + " (" + CategoryWord(cat) + ") does not go on now: " + string.Join("; ", whyNot.ToArray()) + " (ride act=unequip what= first)"
                    : "a " + MountKind(e) + " has no place for " + CategoryWord(cat));
            }
            var dummy = new DummySlot(stack.Clone());
            dummy.Itemstack.StackSize = 1;
            IAttachedInteractions iai = stack.Collectible.GetCollectibleInterface<IAttachedInteractions>();
            if (iai != null && !iai.OnTryAttach(dummy, slot, e)) throw new TaskFail("it does not go on (the game says no)");
            ItemSlot into = att.Inventory[slot];
            if (from.TryPutInto(sapi.World, into, 1) <= 0) throw new TaskFail("it did not go on");
            from.MarkDirty();
            stack.Collectible.GetCollectibleInterface<IAttachedListener>()?.OnAttached(into, slot, e, bot);
            att.storeInv();
            e.MarkShapeModified();
            sapi.World.BlockAccessor.GetChunkAtBlockPos(e.ServerPos.AsBlockPos)?.MarkModified();
            SaveBag();
            sapi.World.PlaySoundAt(new AssetLocation("sounds/player/build"), e, null, true, 16, 0.6f);
            yield return 0.5;
            JObject row = MountRow(e, e.ServerPos.DistanceTo(bot.ServerPos.XYZ));
            RideReport(new List<JObject> { row });
            job.Status = "put " + GearWord(into.Itemstack) + " (" + into.Itemstack.Collectible.Code.Path + ") on mount #" + e.EntityId + ": " + MountLine(row);
        }

        IEnumerable<object> RideUnequip(JObject o)
        {
            string what = ((string)o["what"] ?? "").ToLowerInvariant();
            Entity e = MountToTend(o);
            if (bot.MountedOn?.Entity == e) throw new TaskFail("I sit on it: ride act=dismount first");
            string why = RideWhyNot(e, true);
            if (why != null) throw new TaskFail("mount #" + e.EntityId + ": " + why);
            var att = e.GetBehavior<EntityBehaviorAttachable>();
            WearableSlotConfig[] cfg = att == null ? null : GearSlots(att);
            if (att == null) throw new TaskFail("mount #" + e.EntityId + " wears nothing");
            int slot = -1;
            for (int i = 0; i < att.Inventory.Count; i++)
            {
                ItemSlot sl = att.Inventory[i];
                if (sl.Empty) continue;
                bool hit = (cfg != null && i < cfg.Length && cfg[i].Code.ToLowerInvariant() == what) || GearIs(sl.Itemstack, what);
                string place = ((string)o["slot"] ?? "").ToLowerInvariant();
                if (place.Length > 0) hit = cfg != null && i < cfg.Length && cfg[i].Code.ToLowerInvariant() == place;
                if (hit) { slot = i; break; }
            }
            if (slot < 0) throw new TaskFail("mount #" + e.EntityId + " wears no " + (what.Length > 0 ? what : "gear"), "no_item");
            foreach (object s in RideWalkUp(e)) yield return s;
            ItemSlot gs = att.Inventory[slot];
            if (gs.Empty) throw new TaskFail("it is off already");
            if (gs.Itemstack.Collectible is ItemMedallion) throw new TaskFail("the medallion marks its owner's ownership: its owner takes it off, not I");
            IMountableSeat seat = RiderSeat(e);
            if (seat?.Passenger != null && cfg != null && slot < cfg.Length && seat.Config?.SelectionBox == cfg[slot].AttachmentPointCode)
                throw new TaskFail("someone sits there: " + seat.Passenger.GetName());
            IAttachedInteractions iai = gs.Itemstack.Collectible.GetCollectibleInterface<IAttachedInteractions>();
            if (iai != null && !iai.OnTryDetach(gs, slot, e)) throw new TaskFail("it does not come off (the game says no: saddlebags with things in them?)");
            string word = GearWord(gs.Itemstack), code = gs.Itemstack.Collectible.Code.Path;
            ItemStack off = gs.Itemstack.Clone();
            off.StackSize = 1;
            ItemStack rest = PutInBag(off);
            if (rest != null) throw new TaskFail("no room in my bag for the " + word, "bag_full");
            // The bag's own listener closes a player's open view of it (CollectibleBehaviorHeldBag.OnDetached wants an
            // EntityPlayer): nobody has it open but the bot, and it is empty (OnTryDetach), so not called for bags.
            if (BagPlaces(gs.Itemstack) == 0) gs.Itemstack.Collectible.GetCollectibleInterface<IAttachedListener>()?.OnDetached(gs, slot, e, bot);
            gs.Itemstack = null;
            gs.MarkDirty();
            att.storeInv();
            e.MarkShapeModified();
            sapi.World.BlockAccessor.GetChunkAtBlockPos(e.ServerPos.AsBlockPos)?.MarkModified();
            yield return 0.5;
            JObject row = MountRow(e, e.ServerPos.DistanceTo(bot.ServerPos.XYZ));
            RideReport(new List<JObject> { row });
            job.Status = "took the " + word + " (" + code + ") off mount #" + e.EntityId + " into my bag; " + MountLine(row);
        }

        // ---- up, along, down ----

        /// <summary>Sits on the seat as a player does after the right click (EntityAgent.TryMount without the player check).</summary>
        bool SitOn(IMountableSeat seat)
        {
            if (agentDoMount == null) agentDoMount = typeof(EntityAgent).GetMethod("doMount", BindingFlags.NonPublic | BindingFlags.Instance);
            if (agentDoMount == null) return false;
            seat.Controls.FromInt(bot.Controls.ToInt());
            agentDoMount.Invoke(bot, new object[] { seat });
            var tree = new TreeAttribute();
            seat.MountableToTreeAttributes(tree);
            bot.WatchedAttributes["mountedOn"] = tree;
            EntityBehavior seatable = seat.MountSupplier?.OnEntity?.GetBehavior("seatable");
            if (seatable != null)
            {
                seatable.ToBytes(true);
                seat.MountSupplier.OnEntity.WatchedAttributes.MarkPathDirty("seatdata");
            }
            bot.WatchedAttributes.MarkPathDirty("mountedOn");
            seat.Controls.StopAllMovement();
            return bot.MountedOn == seat;
        }

        IEnumerable<object> RideGetUp(Entity e)
        {
            if (bot.MountedOn?.Entity == e) yield break;
            if (bot.MountedOn != null) throw new TaskFail("I sit on something else: ride act=dismount first");
            string why = RideWhyNot(e);
            if (why != null) throw new TaskFail("mount #" + e.EntityId + ": " + why);
            if (!HasGear(e, "isSaddle")) throw new TaskFail("mount #" + e.EntityId + " has no saddle: the game lets no one ride without one (ride act=equip what=saddle)", "no_saddle");
            if (!HasGear(e, "isBridle")) throw new TaskFail("mount #" + e.EntityId + " has no bridle: without one it does not turn (ride act=equip what=bridle)", "no_bridle");
            // Tied to a post: off the rope first, as a player unties it (22.10 10:53 e441 Клод: «отвязывать нечем»).
            if (e.WatchedAttributes.HasAttribute("clothIds")) foreach (object s in UntieMount(e)) yield return s;
            foreach (object s in RideWalkUp(e)) yield return s;
            why = RideWhyNot(e);
            if (why != null) throw new TaskFail("mount #" + e.EntityId + ": " + why);
            ResetBody();
            IMountableSeat seat = RiderSeat(e);
            KeepRiddenMoving(e);
            if (!SitOn(seat))
            {
                StopRiddenMoving();
                throw new TaskFail("could not get up on mount #" + e.EntityId);
            }
            // Who took it and from where: on the animal itself, for its owner and anyone after (kept till it is brought back).
            ITreeAttribute mark = RideMark(e, true);
            if (mark.GetString("takenBy") == null)
            {
                mark.SetString("takenBy", botName);
                mark["takenFrom"] = new DoubleArrayAttribute(new[] { e.ServerPos.X, e.ServerPos.Y, e.ServerPos.Z });
                mark.SetDouble("takenHours", sapi.World.Calendar.TotalHours);
                mark.RemoveAttribute("returnedBy");
                mark.RemoveAttribute("returnedHours");
            }
            mark.SetString("rider", botName);
            mark.RemoveAttribute("leftBy");
            mark.RemoveAttribute("leftAt");
            mark.RemoveAttribute("leftHours");
            yield return 0.6;
            if (bot.MountedOn?.Entity != e)
            {
                StopRiddenMoving();
                throw new TaskFail("I slid off mount #" + e.EntityId);
            }
        }

        // With no player near the game neither thinks for a creature nor moves it (State Inactive, IsTracked 0, PhysicsManager):
        // while it is ridden its AI ticks and its body steps at 30 a second, as the bot's own (Body.cs) and a led one (Rope.cs).
        long rideTick;
        Entity rideTickOn;
        EnumEntityState rideWas;

        void KeepRiddenMoving(Entity e)
        {
            if (rideTickOn == e) return;
            StopRiddenMoving();
            rideTickOn = e;
            rideWas = e.State;
            var physics = e.GetBehavior<EntityBehaviorControlledPhysics>();
            var acc = new float[1];
            rideTick = sapi.Event.RegisterGameTickListener(dt => MoveCreature(e, physics, acc, dt), 20);
        }

        void StopRiddenMoving()
        {
            if (rideTickOn == null) return;
            sapi.Event.UnregisterGameTickListener(rideTick);
            if (rideTickOn.Alive && rideTickOn.IsTracked == 0 && rideWas != EnumEntityState.Active) rideTickOn.State = rideWas;
            rideTickOn = null;
        }

        /// <summary>Down beside it, as a player gets off (to the side where there is room); it stays where it is.</summary>
        void GetDown(Entity e, bool left)
        {
            GaitIdle(e);
            if (bot.MountedOn != null) bot.TryUnmount();
            StopRiddenMoving();
            if (e == null) return;
            ITreeAttribute mark = RideMark(e, true);
            mark.RemoveAttribute("rider");
            if (left)
            {
                mark.SetString("leftBy", botName);
                mark["leftAt"] = new DoubleArrayAttribute(new[] { e.ServerPos.X, e.ServerPos.Y, e.ServerPos.Z });
                mark.SetDouble("leftHours", sapi.World.Calendar.TotalHours);
            }
        }

        object GaitsOf(EntityBehaviorGait g)
        {
            if (gaitsField == null) gaitsField = typeof(EntityBehaviorGait).GetField("Gaits", BindingFlags.Public | BindingFlags.Instance);
            return gaitsField?.GetValue(g);
        }

        /// <summary>The mount's gait by its code (walk, trot, canter, sprint), as the rider's keys set it; null if it has none.</summary>
        GaitMeta Gait(Entity e, string code)
        {
            var g = e.GetBehavior<EntityBehaviorGait>();
            var all = g == null ? null : GaitsOf(g) as System.Collections.IEnumerable;
            if (all == null) return null;
            foreach (object kv in all)
            {
                Type t = kv.GetType();
                if ((string)t.GetProperty("Key").GetValue(kv) == code) return t.GetProperty("Value").GetValue(kv) as GaitMeta;
            }
            return null;
        }

        void GaitIdle(Entity e)
        {
            if (e == null) return;
            e.GetBehavior<EntityBehaviorTaskAI>()?.PathTraverser?.Stop();
            try { e.GetBehavior<EntityBehaviorGait>()?.SetIdle(); } catch (Exception) { }
            (e as EntityAgent)?.Controls.StopAllMovement();
        }

        /// <summary>
        /// One stretch on the mount's back: the animal finds its own way there (its pathfinder, its body, its step and fall)
        /// and goes at the gait's speed. False (and why) where it does not go: no way for it, a shut door on its way (it
        /// opens none), stuck, the rider thrown.
        /// </summary>
        IEnumerable<object> RideLegTo(Entity e, Vec3d goal, string gaitCode, double reach, string[] why)
        {
            var ai = e.GetBehavior<EntityBehaviorTaskAI>();
            WaypointsTraverser trav = ai?.PathTraverser as WaypointsTraverser;
            if (trav == null) { why[0] = "it goes by no path of its own"; yield break; }
            GaitMeta gait = Gait(e, gaitCode) ?? Gait(e, "trot") ?? Gait(e, "walk");
            if (gait == null || gait.MoveSpeed <= 0) { why[0] = "it has no gait to go in"; yield break; }
            bool done = false, stuck = false, noPath = false;
            trav.NavigateTo(goal, gait.MoveSpeed, (float)reach, () => done = true, () => stuck = true, () => noPath = true, false, PathDepth, 1, EnumAICreatureType.LandCreature);
            yield return null;
            if (noPath || !trav.Active && !done)
            {
                why[0] = "no way it walks to " + P(goal);
                yield break;
            }
            // A shut door on its way: it opens none (the rider gets down there).
            var way = TraverserWaypoints(trav);
            if (way != null && ShutDoorOn(way))
            {
                trav.Stop();
                why[0] = "a shut door on its way to " + P(goal);
                yield break;
            }
            var eb = e.GetBehavior<EntityBehaviorGait>();
            try { eb.CurrentGait = gait; } catch (Exception) { }
            double start = Seconds, lastGain = Seconds, best = HorizDist(e.ServerPos.XYZ, goal);
            double timeout = 12 + best * 1.2;
            while (!done)
            {
                if (bot.MountedOn?.Entity != e) { why[0] = "I came off its back at " + P(bot.ServerPos.XYZ); trav.Stop(); yield break; }
                if (!e.Alive) { why[0] = "it died under me"; yield break; }
                if (stuck) { why[0] = "it got stuck at " + P(e.ServerPos.XYZ); yield break; }
                double d = HorizDist(e.ServerPos.XYZ, goal);
                if (d <= reach + 0.3) break;
                if (d < best - 0.5) { best = d; lastGain = Seconds; }
                if (Seconds - lastGain > 6) { trav.Stop(); why[0] = "it gets no nearer to " + P(goal) + " (at " + P(e.ServerPos.XYZ) + ")"; yield break; }
                if (Seconds - start > timeout) { trav.Stop(); why[0] = "it took too long to " + P(goal); yield break; }
                // the gait as the keys hold it (the game's own may drop it on a stop)
                if (eb != null && eb.CurrentGait != gait && !e.Swimming) { try { eb.CurrentGait = gait; } catch (Exception) { } }
                yield return null;
            }
            trav.Stop();
        }

        static FieldInfo travWaypointsField;

        List<Vec3d> TraverserWaypoints(WaypointsTraverser t)
        {
            if (travWaypointsField == null)
            {
                Type tt = typeof(WaypointsTraverser);
                travWaypointsField = tt.GetField("waypoints", BindingFlags.NonPublic | BindingFlags.Instance);
            }
            var list = travWaypointsField?.GetValue(t) as System.Collections.IList;
            if (list == null) return null;
            var pts = new List<Vec3d>();
            foreach (object o in list) if (o is Vec3d v) pts.Add(v);
            return pts.Count > 1 ? pts : null;
        }

        /// <summary>The ground a stretch ends on: the column's feet cell along the line, out of water (searched a little either way).</summary>
        /// <summary>
        /// The ground a stretch ends on: len along the line to the target, side metres to its left (minus: right) — the
        /// ground nearest the mount's height in that column (Jobs.cs GroundNear: not a roof, not a crown, out of water),
        /// looked for a little nearer or farther along when that column has none (a pond, a house).
        /// </summary>
        Vec3d LegGoal(Vec3d from, Vec3d target, double len, double side = 0)
        {
            double dx = target.X - from.X, dz = target.Z - from.Z, dist = Math.Sqrt(dx * dx + dz * dz);
            if (dist <= len && side == 0) return target;
            if (dist < 0.5) return null;
            double ux = dx / dist, uz = dz / dist;
            double along = Math.Min(len, dist);
            for (int k = 0; k <= 8; k++)
            {
                foreach (int sign in new[] { -1, 1 })
                {
                    double a = along + sign * k * 2;
                    if (a <= 2 || a > dist + 0.5) continue;
                    int x = (int)Math.Floor(from.X + ux * a - uz * side), z = (int)Math.Floor(from.Z + uz * a + ux * side);
                    int y = GroundNear(x, z, from.Y);
                    if (y != NoFeet && !RouteWet(new BlockPos(x, y, z, 0))) return new Vec3d(x + 0.5, y, z + 0.5);
                    if (k == 0) break;
                }
            }
            return null;
        }

        // The ways a stretch is tried, in turn, when the mount will not go the straight one: shorter, then round to either side.
        static readonly double[][] RideTries = { new[] { 1.0, 0 }, new[] { 0.5, 0 }, new[] { 1.0, 12 }, new[] { 1.0, -12 }, new[] { 1.0, 24 }, new[] { 1.0, -24 } };

        /// <summary>
        /// Why the mount gets out by no way here (said honestly, e442): a door or gate on the walker's own way from it to the
        /// target is too narrow or too low for the mount's body (an elk 1.3 wide, 1.5 high: it needs an opening two blocks
        /// wide and two high); null when there is nothing such on that way.
        /// </summary>
        string NarrowWayWhy(Entity e, Vec3d target)
        {
            List<Vec3d> way = WayWith(e.ServerPos.XYZ, target, bot.CollisionBox, PathDepth, 1);
            if (way == null) return null;
            Cuboidf body = e.CollisionBox;
            for (int i = 1; i < way.Count; i++)
            {
                Vec3d prev = way[i - 1], w = way[i];
                int steps = Math.Max(1, (int)Math.Ceiling(prev.DistanceTo(w) / 0.5));
                for (int k = 1; k <= steps; k++)
                {
                    double f = (double)k / steps;
                    var c = new BlockPos((int)Math.Floor(prev.X + (w.X - prev.X) * f), (int)Math.Floor(prev.Y + (w.Y - prev.Y) * f + 0.01), (int)Math.Floor(prev.Z + (w.Z - prev.Z) * f), 0);
                    bool opened;
                    if (!IsDoor(c, out opened)) continue;
                    BlockPos a, b;
                    bool wide = false;
                    if (DoorSides(c, out a, out b))
                    {
                        // the cells beside the doorway across the way: a second wing or open air makes it two wide
                        bool alongX = a.X == c.X;
                        foreach (int d in new[] { 1, -1 })
                        {
                            BlockPos side = alongX ? c.AddCopy(d, 0, 0) : c.AddCopy(0, 0, d);
                            bool o2;
                            if ((Free(side) && Free(side.UpCopy())) || IsDoor(side, out o2)) wide = true;
                        }
                    }
                    bool high = Free(c.UpCopy()) || IsDoor(c.UpCopy(), out opened);
                    if (wide && high) continue;
                    return "the way out goes through the " + sapi.World.BlockAccessor.GetBlock(c).Code.Path + " at " + P(c) + ": "
                        + (!wide ? "one block wide" : "one block high") + ", too " + (!wide ? "narrow" : "low") + " for " + ("aeiou".IndexOf(MountKind(e)[0]) >= 0 ? "an " : "a ") + MountKind(e)
                        + " (" + N(body.Width) + " wide, " + N(body.Height) + " high: it needs an opening two blocks wide and two high)";
                }
            }
            return null;
        }

        /// <summary>
        /// On the mount's back to the target, stretch by stretch; where it does not go (a door, a ravine, water it will not
        /// swim, no way for its body), down off it there and on foot the rest of the way (the walk as always: doors,
        /// ladders, steps). done[0] meters ridden, done[1] 1 if it was left behind on the way.
        /// </summary>
        IEnumerable<object> RideAlong(Entity e, Vec3d target, double near, double[] done, string[] stop)
        {
            Vec3d last = e.ServerPos.XYZ.Clone();
            int fails = 0;
            while (HorizDist(e.ServerPos.XYZ, target) > Math.Max(near, 1.5) || Math.Abs(e.ServerPos.Y - target.Y) > 2.5)
            {
                double left = HorizDist(e.ServerPos.XYZ, target);
                // the land of the next stretch loaded, as a rider's view loads it
                int x1 = (int)Math.Min(e.ServerPos.X, target.X) - 16, x2 = (int)Math.Max(e.ServerPos.X, target.X) + 16;
                int z1 = (int)Math.Min(e.ServerPos.Z, target.Z) - 16, z2 = (int)Math.Max(e.ServerPos.Z, target.Z) + 16;
                if (left > 64)
                {
                    double f = 64 / left;
                    x1 = (int)Math.Min(e.ServerPos.X, e.ServerPos.X + (target.X - e.ServerPos.X) * f) - 16;
                    x2 = (int)Math.Max(e.ServerPos.X, e.ServerPos.X + (target.X - e.ServerPos.X) * f) + 16;
                    z1 = (int)Math.Min(e.ServerPos.Z, e.ServerPos.Z + (target.Z - e.ServerPos.Z) * f) - 16;
                    z2 = (int)Math.Max(e.ServerPos.Z, e.ServerPos.Z + (target.Z - e.ServerPos.Z) * f) + 16;
                }
                for (int i = 0; i < 40 && LoadArea(x1, z1, x2, z2) > 0; i++) yield return 0.25;
                // The straight stretch, then a shorter one, then round to either side (a fence, a pond, a house in the way:
                // 22.10 e442 the elk at the base's yard, «no way it walks» to every point straight on).
                Vec3d goal = null;
                for (; fails < RideTries.Length && goal == null; fails++)
                {
                    goal = LegGoal(e.ServerPos.XYZ, target, RideLeg * RideTries[fails][0], RideTries[fails][1]);
                    if (goal == null) Progress("on mount #" + e.EntityId + ": no ground to ride on that way (water, a house)");
                }
                fails--;
                if (goal == null)
                {
                    stop[0] = (NarrowWayWhy(e, target) ?? "no ground to ride on ahead (water, a drop)") + " — from " + P(e.ServerPos.XYZ);
                    yield break;
                }
                bool lastLeg = goal == target;
                string gait = left > 12 ? "sprint" : "trot";
                var why = new string[1];
                foreach (object s in RideLegTo(e, goal, gait, lastLeg ? Math.Max(near, 1.5) : 2.5, why)) yield return s;
                done[0] += HorizDist(last, e.ServerPos.XYZ);
                last = e.ServerPos.XYZ.Clone();
                if (why[0] == null) { fails = 0; continue; }
                if (bot.MountedOn?.Entity != e || !e.Alive) { stop[0] = why[0]; yield break; }
                Progress("on mount #" + e.EntityId + ": " + why[0] + (fails + 1 < RideTries.Length ? "; another way" : ""));
                if (++fails >= RideTries.Length)
                {
                    stop[0] = (NarrowWayWhy(e, target) ?? why[0]) + " — no way round for it from " + P(e.ServerPos.XYZ);
                    yield break;
                }
                yield return null;
            }
        }

        IEnumerable<object> RideMountOnly(JObject o)
        {
            Entity e = MountOf(o);
            foreach (object s in RideGetUp(e)) yield return s;
            job.Status = "up on mount #" + e.EntityId + " (" + MountKind(e) + (GameOwner(e) != null ? ", " + GameOwner(e) + "'s" : "") + ") at " + P(e.ServerPos.XYZ)
                + "; I get down when this order ends (ride act=to x= z= rides somewhere)";
            // Sitting while the order lasts (stay=sec), then down: the next order walks or rides on its own.
            double until = Seconds + Math.Max(1, Math.Min(600, (double?)o["stay"] ?? 5));
            try
            {
                while (Seconds < until && bot.MountedOn?.Entity == e) yield return 0.5;
            }
            finally
            {
                if (bot != null && bot.MountedOn?.Entity == e) GetDown(e, true);
                StopRiddenMoving();
            }
        }

        IEnumerable<object> RideDismountSkill(JObject o)
        {
            Entity e = bot.MountedOn?.Entity;
            if (e == null || !IsMount(e)) { job.Status = "I am on foot already"; yield break; }
            GetDown(e, true);
            yield return 0.5;
            RideReport(new List<JObject> { MountRow(e, e.ServerPos.DistanceTo(bot.ServerPos.XYZ)) });
            job.Status = "down off mount #" + e.EntityId + "; it stays at " + P(e.ServerPos.XYZ) + (GameOwner(e) != null ? " (" + GameOwner(e) + "'s)" : "");
        }

        IEnumerable<object> RideTo(JObject o)
        {
            Vec3d target = TargetOf(o);
            // x z with no y: its land loaded first, then the ground nearest the bot's height in that column (Jobs.cs GroundNear,
            // e443: not the mill's roof, not 1 for a column not loaded yet).
            if (o["y"] == null && o["pos"] == null && o["player"] == null && o["x"] != null)
            {
                int cx = (int)Math.Floor(target.X), cz = (int)Math.Floor(target.Z);
                if (HorizDist(bot.ServerPos.XYZ, target) <= 1024)
                    for (int i = 0; i < 40 && LoadArea(cx, cz, cx, cz) > 0; i++) yield return 0.25;
                int fy = GroundNear(cx, cz, bot.ServerPos.Y);
                if (fy != NoFeet) target = new Vec3d(target.X, fy, target.Z);
                else if (target.Y <= 2) throw new TaskFail("the ground at " + cx + " " + cz + " is not known from here (its land did not load): ride nearer first or give y", "not_loaded");
            }
            double near = (double?)o["near"] ?? 2;
            double dist0 = HorizDist(bot.ServerPos.XYZ, target);
            Entity e = null;
            string none = null;
            try
            {
                e = MountOf(o);
            }
            catch (TaskFail f)
            {
                if ((bool?)o["walk"] == false) throw;
                none = f.Message;
            }
            if (e == null)
            {
                // no mount to take: on foot, as always
                Progress("no mount to ride (" + none + "): on foot");
                foreach (object s in WalkTo(target, near)) yield return s;
                job.Status = "walked to " + P(bot.ServerPos.XYZ) + " (no mount: " + none + ")";
                yield break;
            }
            if (bot.MountedOn?.Entity != e && dist0 < RideMinRide && (bool?)o["force"] != true)
            {
                foreach (object s in WalkTo(target, near)) yield return s;
                job.Status = "walked to " + P(bot.ServerPos.XYZ) + ": " + N(dist0) + " m is no ride";
                yield break;
            }
            double t0 = Seconds;
            // Getting up may fail (no saddle, tied, someone's no): on foot then, saying why, unless only a ride will do.
            string noRide = null;
            IEnumerator<object> up = RideGetUp(e).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!up.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    if ((bool?)o["walk"] == false) throw;
                    noRide = f.Message;
                    break;
                }
                yield return up.Current;
            }
            if (noRide != null)
            {
                Progress("could not ride (" + noRide + "): on foot");
                foreach (object s in WalkTo(target, near)) yield return s;
                job.Status = "walked to " + P(bot.ServerPos.XYZ) + " — could not ride: " + noRide;
                yield break;
            }
            var done = new double[2];
            var stop = new string[1];
            bool stay = (bool?)o["stay"] == true;
            try
            {
                foreach (object s in RideAlong(e, target, near, done, stop)) yield return s;
            }
            finally
            {
                if (bot != null && bot.MountedOn?.Entity == e && (!stay || stop[0] != null || job == null)) GetDown(e, true);
                else if (e != null) GaitIdle(e);
                if (bot == null || bot.MountedOn?.Entity != e) StopRiddenMoving();
            }
            double rodeSec = Seconds - t0;
            string owner = GameOwner(e) ?? NpcOwner(e);
            string whose = owner != null && !string.Equals(owner, botName, StringComparison.OrdinalIgnoreCase) ? " — " + owner + "'s mount: bring it back (ride act=back mount=" + e.EntityId + ") or tell " + owner + " where it is" : "";
            RideReport(new List<JObject> { MountRow(e, e.ServerPos.DistanceTo(bot.ServerPos.XYZ)) });
            if (stop[0] != null)
            {
                Progress("rode " + N(done[0]) + " m; mount #" + e.EntityId + " left at " + P(e.ServerPos.XYZ) + " (" + stop[0] + "): on foot the rest");
                // Left by a gate it does not pass, the beast stood frozen in the bot's own way through it (no player near:
                // the game neither moves it nor lets it be pushed) — 22.10 10:58 «caught on the way» six times at the base's
                // gate beside the elk: let it be pushed while the bot walks past (Rope.cs WakeFor).
                WakeFor(e, 40);
                // Still by the post it was untied from (it could not get out): tied back to it before walking off.
                int[] wasTied = (RideMark(e, false)?["tiedAt"] as IntArrayAttribute)?.value;
                string retied = "";
                if (wasTied != null && wasTied.Length == 3 && Center(new BlockPos(wasTied[0], wasTied[1], wasTied[2], 0)).DistanceTo(e.ServerPos.XYZ) <= 6)
                {
                    var no = new string[1];
                    foreach (object s in TieMount(e, new BlockPos(wasTied[0], wasTied[1], wasTied[2], 0), no)) yield return s;
                    if (no[0] == null && e.WatchedAttributes.HasAttribute("clothIds")) retied = "; tied it back to its post";
                }
                string fail = null;
                IEnumerator<object> walk = WalkTo(target, near).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                string head = "rode " + N(done[0]) + " m on mount #" + e.EntityId + " in " + N(rodeSec) + " s, left it at " + P(e.ServerPos.XYZ) + " (" + stop[0] + ")" + retied;
                if (fail != null) throw new TaskFail(head + "; on foot: " + fail + whose);
                job.Status = head + "; walked the rest to " + P(bot.ServerPos.XYZ) + whose;
                yield break;
            }
            // It stood tied when taken: tied again where it is left — to the same post when that is by, else a fence or post
            // within 5 m (e441); none, or no rope: left loose, and said so.
            string tied = "";
            int[] was = (RideMark(e, false)?["tiedAt"] as IntArrayAttribute)?.value;
            if (was != null && was.Length == 3 && bot.MountedOn?.Entity != e && (bool?)o["tie"] != false)
            {
                var no = new string[1];
                foreach (object s in TieMount(e, new BlockPos(was[0], was[1], was[2], 0), no)) yield return s;
                tied = no[0] == null && e.WatchedAttributes.HasAttribute("clothIds") ? "; tied it up" : "; left it loose (" + no[0] + ")";
            }
            job.Status = "rode " + N(done[0]) + " m on mount #" + e.EntityId + " in " + N(rodeSec) + " s (" + N(done[0] / Math.Max(1, rodeSec)) + " m/s) to "
                + P(bot.ServerPos.XYZ) + (stay && bot.MountedOn?.Entity == e ? "; still on it" : "; down, it stays here") + tied + whose;
        }

        IEnumerable<object> RideBack(JObject o)
        {
            Entity e = MountOf(o, false);
            ITreeAttribute mark = RideMark(e, false);
            double[] from = (mark?["takenFrom"] as DoubleArrayAttribute)?.value;
            if (from == null || from.Length != 3) throw new TaskFail("mount #" + e.EntityId + " has no place it was taken from (nobody took it, or it was brought back)");
            var home = new Vec3d(from[0], from[1], from[2]);
            var args = new JObject { ["mount"] = e.EntityId.ToString(), ["pos"] = new JArray(home.X, home.Y, home.Z), ["near"] = 1.5, ["force"] = true, ["walk"] = false };
            foreach (object s in RideTo(args)) yield return s;
            if (HorizDist(e.ServerPos.XYZ, home) > 6)
                throw new TaskFail("mount #" + e.EntityId + " is at " + P(e.ServerPos.XYZ) + ", not yet back at " + P(home) + ": " + job.Status);
            if (bot.MountedOn?.Entity == e) GetDown(e, false);
            mark = RideMark(e, true);
            string taker = mark.GetString("takenBy");
            foreach (string k in new[] { "takenBy", "takenFrom", "takenHours", "leftBy", "leftAt", "leftHours", "rider" }) mark.RemoveAttribute(k);
            mark.SetString("returnedBy", botName);
            mark.SetDouble("returnedHours", sapi.World.Calendar.TotalHours);
            RideReport(new List<JObject> { MountRow(e, e.ServerPos.DistanceTo(bot.ServerPos.XYZ)) });
            job.Status = "brought mount #" + e.EntityId + " back to " + P(e.ServerPos.XYZ) + " (taken by " + (taker ?? "?") + ")"
                + (GameOwner(e) != null ? "; it is " + GameOwner(e) + "'s" : "");
        }

        IEnumerable<object> RideDebugOwner(JObject o)
        {
            Entity e = MountOf(o, false);
            var t = new TreeAttribute();
            t.SetString("uid", "test-" + ((string)o["owner"] ?? "player"));
            t.SetString("name", (string)o["owner"] ?? "player");
            e.WatchedAttributes["ownedby"] = t;
            e.WatchedAttributes.MarkPathDirty("ownedby");
            job.Status = "mount #" + e.EntityId + " is " + GameOwner(e) + "'s (test)";
            yield break;
        }

        IEnumerable<object> RideClaim(JObject o, bool claim)
        {
            Entity e = MountOf(o, false);
            string owner = GameOwner(e), npc = NpcOwner(e);
            if (claim)
            {
                if (owner != null) throw new TaskFail("it is " + owner + "'s by its medallion: not mine to call my own");
                if (npc != null && !string.Equals(npc, botName, StringComparison.OrdinalIgnoreCase)) throw new TaskFail("it is " + npc + "'s already");
                foreach (object s in RideWalkUp(e)) yield return s;
                e.Attributes.SetString("claudebotOwner", botName);
                job.Status = "mount #" + e.EntityId + " (" + MountKind(e) + ") is mine now (for the residents; a player's medallion would make it theirs)";
            }
            else
            {
                if (!string.Equals(npc, botName, StringComparison.OrdinalIgnoreCase)) throw new TaskFail("it is not mine" + (npc != null ? ": it is " + npc + "'s" : ""));
                e.Attributes.RemoveAttribute("claudebotOwner");
                job.Status = "mount #" + e.EntityId + " is no longer mine";
            }
            RideReport(new List<JObject> { MountRow(e, e.ServerPos.DistanceTo(bot.ServerPos.XYZ)) });
        }
    }

    /// <summary>
    /// A resident never stays sitting on a mount across a restart: the game puts a rider back on its seat only if a player
    /// (EntityAgent.TryMount → CanMount), so a resident saved sitting would be glued to an empty seat. Down before the
    /// server stops; one found so on load is set down.
    /// </summary>
    public class RidingGuard : ModSystem
    {
        ICoreServerAPI sapi;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            api.Event.ServerRunPhase(EnumServerRunPhase.Shutdown, () => SetDown(false));
            api.Event.OnEntityLoaded += Seen;
            api.Event.OnEntitySpawn += Seen;
            api.Event.OnEntityDespawn += (e, why) => residents.Remove(e);
        }

        readonly List<Entity> residents = new List<Entity>();

        void Seen(Entity e)
        {
            if (!Resident(e)) return;
            if (!residents.Contains(e)) residents.Add(e);
            Check(e, true);
        }

        static bool Resident(Entity e) => e is EntityPlayerBot && e.Attributes.GetString("claudebot") != null;

        void Check(Entity e, bool onlyStale)
        {
            if (!Resident(e)) return;
            var a = (EntityAgent)e;
            if (a.MountedOn == null || a.MountedOn is BlockEntityBed) return;
            if (onlyStale && a.MountedOn.Passenger == e) return;
            try { a.TryUnmount(); } catch (Exception) { }
            if (a.WatchedAttributes.HasAttribute("mountedOn")) a.WatchedAttributes.RemoveAttribute("mountedOn");
        }

        void SetDown(bool onlyStale)
        {
            foreach (Entity e in residents.ToArray()) if (e.Alive) Check(e, onlyStale);
        }
    }
}
