using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Animals as a player of 1.22 gets them (11.10, the steward's husbandry): a trap set with bait — a reed basket trap for
    /// chickens and hares, a crate trap for bigger ones — and the game's own animals walk in for it (the trap is a food
    /// source their minds seek, as a trough is; only while a player is near, as all creatures think); the one trapped is
    /// carried home in its container and let out in a pen (BlockBehaviorCreatureContainer.ReleaseCreature: the game's own,
    /// with a byEntity). The bot remembers its traps (TrapsAttr) and takes up only those, and others' only with any=true.
    ///  - animals [r=48] [x= z=]: what lives round about, which trap takes it and with what bait;
    ///  - trap [what=small|large] [bait=code] [x= z= | pos=] [r=6]: sets a trap from the bag on firm ground there;
    ///  - traps [r=48] [take=true] [any=true]: the state of its traps; take=true goes and takes what is in them;
    ///  - release [x= z= | pos=] [what=]: lets the creatures in the bag's containers out there.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const string TrapsAttr = "claudebotTraps";      // "x,y,z;x,y,z": the bot's own traps (its memory, saved with the body)

        /// <summary>The trap that takes this creature (small or large) and its chance, or null.</summary>
        static string TrapKindOf(Entity e, out float chance)
        {
            chance = 0;
            JsonObject a = e == null || e.Properties == null ? null : e.Properties.Attributes;
            JsonObject t = a == null ? null : a["trappable"];
            if (t == null || !t.Exists) return null;
            foreach (string k in new[] { "small", "large" })
            {
                if (!t[k].Exists) continue;
                float c = t[k]["trapChance"].AsFloat(0);
                if (c > 0)
                {
                    chance = c;
                    return k;
                }
            }
            return null;
        }

        /// <summary>The food tags a creature is keen on (weight 0.6 and more: what a trap's bait must be).</summary>
        static List<string> BaitTagsOf(Entity e)
        {
            var tags = new List<string>();
            JsonObject a = e == null || e.Properties == null ? null : e.Properties.Attributes;
            JsonObject d = a == null ? null : a["creatureDiet"];
            if (d == null || !d.Exists || !d["weightedFoodTags"].Exists) return tags;
            foreach (JsonObject w in d["weightedFoodTags"].AsArray())
            {
                if (w["weight"].AsFloat(0) >= 0.6f && w["code"].Exists) tags.Add(w["code"].AsString());
            }
            return tags;
        }

        List<BlockPos> MyTraps()
        {
            var list = new List<BlockPos>();
            string s = bot == null ? null : bot.Attributes.GetString(TrapsAttr);
            if (string.IsNullOrEmpty(s)) return list;
            foreach (string part in s.Split(';'))
            {
                string[] xyz = part.Split(',');
                int x, y, z;
                if (xyz.Length == 3 && int.TryParse(xyz[0], out x) && int.TryParse(xyz[1], out y) && int.TryParse(xyz[2], out z))
                    list.Add(new BlockPos(x, y, z, 0));
            }
            return list;
        }

        void SaveMyTraps(List<BlockPos> traps)
        {
            var parts = new List<string>();
            foreach (BlockPos p in traps) parts.Add(p.X + "," + p.Y + "," + p.Z);
            bot.Attributes.SetString(TrapsAttr, string.Join(";", parts.ToArray()));
        }

        /// <summary>animals: the creatures round about, by kind, with the trap and the bait that would take them; look=true —
        /// each one in sight, as a player sees it looking at it (AnimalsLook).</summary>
        IEnumerable<object> AnimalsSkill(JObject o)
        {
            if ((bool?)o["look"] ?? false)
            {
                job.Status = AnimalsLook(o);
                yield break;
            }
            int r = Math.Max(8, Math.Min(96, (int?)o["r"] ?? 48));
            Vec3d at = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            var count = new Dictionary<string, int>();
            var near = new Dictionary<string, Entity>();
            var bodies = new Dictionary<string, int>();         // carcasses lying (e434): their numbers with look=true
            foreach (Entity e in sapi.World.GetEntitiesAround(at, r, Math.Max(8, r / 2), en => IsAnimal(en) || IsCarcass(en)))
            {
                string code = e.Code.ToShortString();
                if (!e.Alive)
                {
                    string state = e.GetBehavior<EntityBehaviorHarvestable>().IsHarvested ? "butchered" : "not butchered";
                    int b;
                    bodies.TryGetValue(state, out b);
                    bodies[state] = b + 1;
                    continue;
                }
                int k;
                count.TryGetValue(code, out k);
                count[code] = k + 1;
                Entity was;
                if (!near.TryGetValue(code, out was) || e.ServerPos.DistanceTo(at) < was.ServerPos.DistanceTo(at)) near[code] = e;
            }
            string carcasses = bodies.Count == 0 ? "" : ". Carcasses lying: " + Summary(bodies)
                + " (their numbers: animals look=true; hunt animal=<number> butchers or empties them to the bones)";
            if (count.Count == 0)
            {
                if (bodies.Count == 0) throw new TaskFail("no animals within " + r + " m of " + P(at) + " (creatures only move while a player is near)");
                job.Status = "no animals alive within " + r + " m" + carcasses;
                yield break;
            }
            var lines = new List<string>();
            foreach (var kv in count)
            {
                Entity e = near[kv.Key];
                float chance;
                string trap = TrapKindOf(e, out chance);
                List<string> bait = BaitTagsOf(e);
                lines.Add(kv.Key + " x" + kv.Value + " (nearest " + (int)e.ServerPos.DistanceTo(at) + " m at " + P(e.ServerPos.XYZ) + "; "
                    + (trap == null ? "no trap takes it" : trap + " trap " + (int)(chance * 100) + "%, bait: " + (bait.Count > 0 ? string.Join("/", bait.ToArray()) : "?"))
                    + ")");
            }
            job.Status = "within " + r + " m: " + string.Join("; ", lines.ToArray()) + carcasses;
            yield break;
        }

        /// <summary>
        /// animals look=true [what=mouflon] [r=16]: each animal in sight from here (nothing in a closed barn), as a player sees
        /// it looking at it — its number (for hunt animal=), its kind with sex and age in the code, generation, weight, last
        /// meal, litter, milk, name (Feeding.cs LookAt); the kinds summed up by generation first. 21.10 19:40 (e425) Аве
        /// counted 9 mouflon rams but could not tell their generations, and the player: «НПС должны иметь возможность считывать
        /// все данные с животных… с полом и поколениями».
        /// </summary>
        string AnimalsLook(JObject o)
        {
            int r = Math.Max(4, Math.Min(32, (int?)o["r"] ?? 16));
            string what = ((string)o["what"] ?? (string)o["text"] ?? "").ToLowerInvariant().Trim();
            Vec3d eye = bot.ServerPos.XYZ.Add(0, bot.LocalEyePos.Y, 0);
            var seen = new List<Entity>();
            var bodies = new List<string>();
            int hidden = 0;
            Vec3d me = bot.ServerPos.XYZ;
            foreach (Entity e in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, r, Math.Max(4, r / 2), en => IsAnimal(en) || IsCarcass(en)))
            {
                if (what.Length > 0 && !e.Code.Path.Contains(what)) continue;
                // Its body, its head, or its back over a pen's fence (a fence's box is a plate 1.5 high to the rays, though a
                // farmer sees the backs of the flock over it); a wall two blocks high or a barn hides it.
                if (!SightClear(eye, e.ServerPos.XYZ.Add(0, Math.Max(0.3, e.LocalEyePos.Y * 0.7), 0))
                    && !SightClear(eye, e.ServerPos.XYZ.Add(0, e.LocalEyePos.Y, 0))
                    && !SightClear(eye, e.ServerPos.XYZ.Add(0, (e.CollisionBox?.Y2 ?? 1f) + 0.2, 0)))
                {
                    hidden++;
                    continue;
                }
                if (e.Alive)
                {
                    seen.Add(e);
                    continue;
                }
                // A body lying there (e434): to butcher, to empty, or butchered and empty — to the bones with hunt animal=.
                var h = e.GetBehavior<EntityBehaviorHarvestable>();
                int left = 0;
                if (h.IsHarvested && h.Inventory != null) foreach (ItemSlot s in h.Inventory) if (!s.Empty) left++;
                if (bodies.Count < 20)
                    bodies.Add("#" + e.EntityId + " " + e.Code.Path + " (" + (!h.IsHarvested ? "not butchered" : left > 0 ? "butchered, " + left + " things left in it" : "butchered, empty")
                        + "; " + N(e.ServerPos.DistanceTo(me)) + " m)");
            }
            string carcasses = bodies.Count == 0 ? "" : ". Carcasses (hunt animal=<number> butchers or empties them to the bones): " + string.Join(", ", bodies.ToArray());
            if (seen.Count == 0)
                return "no " + (what.Length > 0 ? what : "animal") + " alive in sight within " + r + " m" + (hidden > 0 ? " (" + hidden + " behind walls: go up to them)" : "") + carcasses;
            seen.Sort((a, b) =>
            {
                int c = string.CompareOrdinal(a.Code.Path, b.Code.Path);
                if (c != 0) return c;
                c = b.WatchedAttributes.GetInt("generation", 0).CompareTo(a.WatchedAttributes.GetInt("generation", 0));
                return c != 0 ? c : a.ServerPos.DistanceTo(me).CompareTo(b.ServerPos.DistanceTo(me));
            });
            // The kinds by generation: «sheep-mouflon-adult-male x9 (generation 2 x1, 1 x5, 0 x3)».
            var kinds = new List<string>();
            for (int i = 0; i < seen.Count;)
            {
                string code = seen[i].Code.Path;
                var gens = new List<string>();
                int j = i;
                while (j < seen.Count && seen[j].Code.Path == code)
                {
                    int g = seen[j].WatchedAttributes.GetInt("generation", 0), n = 0;
                    while (j < seen.Count && seen[j].Code.Path == code && seen[j].WatchedAttributes.GetInt("generation", 0) == g) { n++; j++; }
                    gens.Add(g + " x" + n);
                }
                kinds.Add(code + " x" + (j - i) + " (generation " + string.Join(", ", gens.ToArray()) + ")");
                i = j;
            }
            var each = new List<string>();
            foreach (Entity e in seen)
            {
                if (each.Count >= 30) break;
                each.Add("#" + e.EntityId + " " + LookAt(e).Text + "; " + N(e.ServerPos.DistanceTo(me)) + " m at " + P(e.ServerPos.XYZ));
            }
            return "in sight within " + r + " m: " + string.Join("; ", kinds.ToArray()) + ". Each: " + string.Join(" | ", each.ToArray())
                + (seen.Count > each.Count ? " | and " + (seen.Count - each.Count) + " more (narrow it: what=, r=)" : "")
                + (hidden > 0 ? ". " + hidden + " more behind walls" : "") + carcasses;
        }

        /// <summary>A cell a trap can stand in: air or grass on firm ground, no water, nobody there, the bot allowed.</summary>
        bool TrapSpot(BlockPos cell, Block trap, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            if (at.Id != 0 && at.Replaceable < 6000) return false;
            if (ba.GetBlock(cell, BlockLayersAccess.Fluid).Id != 0) return false;
            BlockPos below = cell.DownCopy();
            if (!ba.GetBlock(below).CanAttachBlockAt(ba, trap, below, BlockFacing.UP)) return false;
            if (ba.GetBlockEntity(cell) != null) return false;
            return !Occupied(cell) && WorkBlocked(cell, forPlayer) == null;
        }

        /// <summary>trap: a trap from the bag set on the ground there, baited (the bait the trap and some creature take).</summary>
        IEnumerable<object> TrapSkill(JObject o)
        {
            string what = ((string)o["what"] ?? "small").ToLowerInvariant();
            bool large = what.StartsWith("l") || what.Contains("crate");
            System.Func<ItemStack, bool> isTrap = st => st != null && st.Block is BlockAnimalTrap
                && st.Collectible.Code.Path.StartsWith(large ? "trapcrate" : "baskettrap");
            int ti = BagFind(isTrap);
            if (ti < 0)
            {
                throw new TaskFail("no " + (large ? "crate trap (trapcrate: 4 planks, 4 metal nails)" : "basket trap (baskettrap-reed: a reed basket and a stick, craft it)")
                    + " in my bag");
            }
            var trap = (BlockAnimalTrap)bag[ti].Itemstack.Block;
            string baitArg = (string)o["bait"];
            System.Func<ItemStack, bool> named = baitArg == null ? null : Matcher(baitArg);
            int bi = -1;
            for (int i = 0; i < bag.Count && bi < 0; i++)
            {
                if (bag[i].Empty || i == ti) continue;
                ItemStack st = bag[i].Itemstack;
                if (named != null && !named(st)) continue;
                if (trap.IsAppetizingBait(sapi, st) && trap.CanFitBait(sapi, st)) bi = i;
            }
            if (bi < 0)
            {
                throw new TaskFail("no bait " + (baitArg != null ? "like " + baitArg + " " : "") + "that a creature takes in this trap "
                    + "(chickens: grain; hares: cabbage, pumpkin; see animals)");
            }
            string forPlayer = ForPlayer(o);
            Vec3d c = o["x"] != null || o["pos"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int r = Math.Max(1, Math.Min(12, (int?)o["r"] ?? 6));
            int cx = (int)Math.Floor(c.X), cy = (int)Math.Floor(c.Y), cz = (int)Math.Floor(c.Z);
            for (int i = 0; i < 40 && LoadArea(cx - r - 2, cz - r - 2, cx + r + 2, cz + r + 2) > 0; i++) yield return 0.25;
            BlockPos spot = null;
            double best = double.MaxValue;
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                    for (int dy = -3; dy <= 3; dy++)
                    {
                        var cell = new BlockPos(cx + dx, cy + dy, cz + dz, 0);
                        double d = Sq(dx) + Sq(dz) + Sq(dy) * 3 + (dx == 0 && dz == 0 && o["x"] == null ? 50 : 0);   // not under its own feet
                        if (d >= best || !TrapSpot(cell, trap, forPlayer)) continue;
                        best = d;
                        spot = cell;
                    }
            if (spot == null) throw new TaskFail("no place for a trap near " + P(c) + " (firm ground, no water, nobody's claim)");
            foreach (object s in ReachFor(spot)) yield return s;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (!TrapSpot(spot, trap, forPlayer)) throw new TaskFail("the place at " + P(spot) + " got taken");
            FaceTowards(new Vec3d(spot.X + 0.5, spot.Y, spot.Z + 0.5));
            PlayAnim("interactstatic");
            yield return 0.6;
            StopAnim("interactstatic");
            ti = BagFind(isTrap);
            if (ti < 0) throw new TaskFail("the trap is gone from my bag");
            string trapCode = CodeOf(bag[ti]);
            if (ba.GetBlock(spot, BlockLayersAccess.Solid).Id != 0) ba.SetBlock(0, spot);          // the grass goes
            ba.SetBlock(trap.BlockId, spot);
            var be = ba.GetBlockEntity(spot) as BlockEntityAnimalTrap;
            if (be == null)
            {
                ba.SetBlock(0, spot);
                throw new TaskFail("the trap would not stand at " + P(spot));
            }
            bag[ti].TakeOut(1);
            bag[ti].MarkDirty();
            // Facing the bot, as the game turns a trap to the one who sets it (BlockAnimalTrap.DoPlaceBlock).
            double ang = Math.Atan2(bot.ServerPos.X - (spot.X + 0.5), bot.ServerPos.Z - (spot.Z + 0.5));
            be.RotationYDeg = (float)(Math.Round(ang / (Math.PI / 8)) * (Math.PI / 8) * 180.0 / Math.PI);
            bi = -1;
            for (int i = 0; i < bag.Count && bi < 0; i++)
            {
                if (bag[i].Empty) continue;
                ItemStack st = bag[i].Itemstack;
                if ((named == null || named(st)) && trap.IsAppetizingBait(sapi, st) && trap.CanFitBait(sapi, st)) bi = i;
            }
            string baitCode = "nothing";
            if (bi >= 0)
            {
                baitCode = CodeOf(bag[bi]);
                be.Inventory[0].Itemstack = bag[bi].TakeOut(1);
                bag[bi].MarkDirty();
                be.TrapState = EnumTrapState.Ready;
            }
            be.Inventory[0].MarkDirty();
            be.MarkDirty(true);
            SaveBag();
            sapi.World.PlaySoundAt(PlantPlaceSound, spot, -0.5, null);
            List<BlockPos> mine = MyTraps();
            mine.Add(spot.Copy());
            SaveMyTraps(mine);
            job.Status = "set a " + trapCode + " at " + P(spot) + " baited with " + baitCode
                + " (creatures go for it only while a player is near; check it with traps); " + CarriedText();
        }

        /// <summary>What a trap holds: ready (bait), trapped (with a creature, or empty: the bait eaten), destroyed.</summary>
        static string TrapStateText(BlockEntityAnimalTrap be)
        {
            ItemSlot s = be.Inventory[0];
            switch (be.TrapState)
            {
                case EnumTrapState.Ready:
                    return "ready, bait " + (s.Empty ? "none" : CodeOf(s));
                case EnumTrapState.Trapped:
                    if (s.Empty) return "sprung, nothing caught (the bait taken)";
                    string cc = s.Itemstack.Attributes.GetString("creaturecode", null);
                    return cc != null ? "caught " + cc : "sprung, " + CodeOf(s);
                case EnumTrapState.Destroyed:
                    return "broken by the animal";
                default:
                    return "empty, no bait";
            }
        }

        /// <summary>traps: its traps (any=true: all within r); take=true: what they hold into the bag, the sprung ones taken up.</summary>
        IEnumerable<object> TrapsSkill(JObject o)
        {
            int r = Math.Max(4, Math.Min(96, (int?)o["r"] ?? 48));
            bool take = (bool?)o["take"] ?? false;
            bool any = (bool?)o["any"] ?? false;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            List<BlockPos> mine = MyTraps();
            var list = new List<BlockPos>();
            foreach (BlockPos p in mine) if (p.DistanceTo(bot.ServerPos.AsBlockPos) <= r) list.Add(p);
            if (any)
            {
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, r, 8, b => b is BlockAnimalTrap, 64))
                {
                    bool have = false;
                    foreach (BlockPos q in list) if (q.Equals(p)) have = true;
                    if (!have) list.Add(p);
                }
            }
            if (list.Count == 0) throw new TaskFail("no traps of mine within " + r + " m (set one: trap)");
            var notes = new List<string>();
            var gone = new List<BlockPos>();
            int caught = 0;
            string forPlayer = ForPlayer(o);
            foreach (BlockPos p in list)
            {
                var be = ba.GetBlockEntity(p) as BlockEntityAnimalTrap;
                if (be == null)
                {
                    gone.Add(p);
                    notes.Add(P(p) + ": gone");
                    continue;
                }
                string state = TrapStateText(be);
                if (!take || be.TrapState == EnumTrapState.Ready || be.TrapState == EnumTrapState.Empty || WorkBlocked(p, forPlayer) != null)
                {
                    notes.Add(P(p) + ": " + state);
                    continue;
                }
                string fail = null;
                IEnumerator<object> reach = ReachToUse(p).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!reach.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return reach.Current;
                }
                if (fail != null)
                {
                    notes.Add(P(p) + ": " + state + ", out of my reach");
                    continue;
                }
                be = ba.GetBlockEntity(p) as BlockEntityAnimalTrap;
                if (be == null) continue;
                FaceTowards(new Vec3d(p.X + 0.5, p.Y + 0.3, p.Z + 0.5));
                PlayAnim("interactstatic");
                yield return 0.6;
                StopAnim("interactstatic");
                // As a player's hand takes it (BlockEntityAnimalTrap.Interact): the container with the creature, or the trap
                // that sprang empty as its container; a broken one breaks into its pieces.
                var got = new List<ItemStack>();
                if (be.TrapState == EnumTrapState.Destroyed)
                {
                    foreach (ItemStack st in ba.GetBlock(p).GetDrops(sapi.World, p, null)) if (st != null) got.Add(st);
                }
                else if (!be.Inventory[0].Empty)
                {
                    got.Add(be.Inventory[0].Itemstack.Clone());
                    be.Inventory[0].Itemstack = null;
                }
                else
                {
                    foreach (ItemStack st in ba.GetBlock(p).GetDrops(sapi.World, p, null)) if (st != null) got.Add(st);
                }
                if (state.StartsWith("caught")) caught++;
                ba.SetBlock(0, p);
                gone.Add(p);
                foreach (ItemStack st in got)
                {
                    ItemStack rest = PutInBag(st);
                    if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(p.X + 0.5, p.Y + 0.3, p.Z + 0.5));
                }
                SaveBag();
                notes.Add(P(p) + ": " + state + " — taken");
            }
            if (gone.Count > 0)
            {
                var keep = new List<BlockPos>();
                foreach (BlockPos q in mine)
                {
                    bool g = false;
                    foreach (BlockPos x in gone) if (x.Equals(q)) g = true;
                    if (!g) keep.Add(q);
                }
                SaveMyTraps(keep);
            }
            job.Status = "traps: " + string.Join("; ", notes.ToArray()) + (take ? "; caught " + caught : "") + "; " + CarriedText();
        }

        /// <summary>The creature a bag stack holds (its code), or null.</summary>
        static string CreatureIn(ItemStack st)
        {
            if (st == null || st.Block == null) return null;
            var cb = st.Block.GetBehavior<BlockBehaviorCreatureContainer>();
            if (cb == null || !cb.HasAnimal(st)) return null;
            return st.Attributes.GetString("creaturecode", null) ?? "a creature";
        }

        /// <summary>release: the creatures in the bag's containers let out on the ground there (a pen), one by one.</summary>
        IEnumerable<object> ReleaseSkill(JObject o)
        {
            string what = (string)o["what"];
            Vec3d c = o["x"] != null || o["pos"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            var freed = new List<string>();
            for (int round = 0; round < 16; round++)
            {
                int ci = -1;
                for (int i = 0; i < bag.Count && ci < 0; i++)
                {
                    string cc = bag[i].Empty ? null : CreatureIn(bag[i].Itemstack);
                    if (cc != null && (what == null || cc.Contains(what))) ci = i;
                }
                if (ci < 0) break;
                // A free cell on firm ground within 3 blocks of the place, where the creature fits.
                IBlockAccessor ba = sapi.World.BlockAccessor;
                int cx = (int)Math.Floor(c.X), cy = (int)Math.Floor(c.Y), cz = (int)Math.Floor(c.Z);
                BlockPos ground = null;
                double best = double.MaxValue;
                for (int dx = -3; dx <= 3; dx++)
                    for (int dz = -3; dz <= 3; dz++)
                        for (int dy = -2; dy <= 2; dy++)
                        {
                            var cell = new BlockPos(cx + dx, cy + dy, cz + dz, 0);
                            double d = Sq(dx) + Sq(dz) + Sq(dy) * 3;
                            if (d >= best || !Standable(cell) || ba.GetBlock(cell, BlockLayersAccess.Fluid).Id != 0) continue;
                            best = d;
                            ground = cell.DownCopy();
                        }
                if (ground == null) throw new TaskFail("no free ground to let it out near " + P(c));
                foreach (object s in ReachFor(ground.UpCopy())) yield return s;
                FaceTowards(new Vec3d(ground.X + 0.5, ground.Y + 1, ground.Z + 0.5));
                PlayAnim("interactstatic");
                yield return 0.6;
                StopAnim("interactstatic");
                string code = CreatureIn(bag[ci].Itemstack);
                var sel = new BlockSelection { Position = ground.Copy(), Face = BlockFacing.UP, HitPosition = new Vec3d(0.5, 1, 0.5) };
                if (!BlockBehaviorCreatureContainer.ReleaseCreature(bag[ci], sel, bot))
                    throw new TaskFail("the " + code + " would not come out at " + P(ground.UpCopy()) + " (no room?)");
                bag[ci].MarkDirty();
                SaveBag();
                freed.Add(code);
                yield return 0.3;
            }
            if (freed.Count == 0) throw new TaskFail("no creature in my bag" + (what != null ? " like " + what : "") + " (" + CarriedText() + ")");
            job.Status = "let out " + string.Join(", ", freed.ToArray()) + " near " + P(c) + "; " + CarriedText();
        }
    }
}
