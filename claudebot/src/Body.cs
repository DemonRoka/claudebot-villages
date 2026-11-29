using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The body: spawning, look, clothes, the bag (a player has a backpack, the vanilla bot only hands and
    /// clothes, so the bag lives in the entity's saved attributes), picking things up when walking over them,
    /// facing, physics with nobody around, and keeping the world loaded around the bot.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int BagSize = 16;
        InventoryGeneric bag;
        // Backpacks three and four: a player carries four, the bot's gear has places for two (17-18).
        InventoryGeneric packs;

        static readonly string[] Outfit =
        {
            "clothes-upperbody-commoner-shirt", "clothes-lowerbody-commoner-trousers",
            "clothes-foot-commoner-boots", "clothes-upperbodyover-commoner-coat",
        };

        // Skin part -> variant (see assets/survival/entities/humanoid/playerbot.json): the first bot's look;
        // the others have their own in the list (BotDef.Look).
        static readonly string[] Look =
        {
            "baseskin", "skin4", "eyecolor", "azure", "underwear", "breeches", "voicetype", "clarinete",
            "voicepitch", "medium", "hairbase", "short-parted", "hairextra", "none", "facialexpression", "kind",
            "mustache", "none", "beard", "brd-stubble", "haircolor", "russet",
        };

        /// <summary>Sends hands and clothes to the clients (the seraph inventory lives in watched attributes).</summary>
        void SyncGear()
        {
            EntityBehaviorSeraphInventory bh = bot == null ? null : bot.GetBehavior<EntityBehaviorSeraphInventory>();
            if (bh != null) bh.storeInv();
        }

        IInventory GearInventory()
        {
            EntityBehaviorSeraphInventory bh = bot == null ? null : bot.GetBehavior<EntityBehaviorSeraphInventory>();
            return bh == null ? null : bh.Inventory;
        }

        string Spawn(JObject o)
        {
            if (bot != null && bot.Alive) return "already in the world at " + P(bot.ServerPos.XYZ);
            Vec3d at = TargetOf(o);
            int bx = (int)Math.Floor(at.X), bz = (int)Math.Floor(at.Z);
            // An entity spawned into an unloaded chunk is never stored.
            if (LoadArea(bx - 32, bz - 32, bx + 32, bz + 32) > 0) throw new TaskFail("the place is not loaded; loading it now, try again in a few seconds");
            if (o["y"] == null && o["pos"] == null && o["player"] == null) at.Y = sapi.World.BlockAccessor.GetRainMapHeightAt(bx, bz) + 1;
            return SpawnAt(at, (float?)o["yaw"] ?? 0f);
        }

        string SpawnAt(Vec3d at, float yaw)
        {
            EntityProperties type = sapi.World.GetEntityType(new AssetLocation("game:playerbot"));
            if (type == null) throw new TaskFail("the game has no playerbot entity type");
            Entity e = sapi.World.ClassRegistry.CreateEntity(type);
            e.Attributes.SetString("claudebot", Version);
            e.Attributes.SetInt("claudebotId", def.Id);        // which bot of the list this body is
            if (keptThings != null)
            {
                // Back in the world with what it had when it was taken out, as a player who logs in again.
                foreach (string k in new[] { "bag", "packs", "spawn" })
                {
                    if (keptThings[k] == null) continue;
                    var tree = TreeAttribute.CreateFromBytes(Convert.FromBase64String((string)keptThings[k]));
                    e.Attributes[k == "bag" ? "claudebotBag" : k == "packs" ? "claudebotPacks" : "claudebotSpawn"] = tree;
                }
                e.Attributes.SetBool("claudebotDressed", true);        // its own clothes, not the starter outfit
                restoring = keptThings;
                keptThings = null;
            }
            e.Pos.SetPos(at);
            e.Pos.Yaw = yaw;
            e.PositionBeforeFalling.Set(at.X, at.Y, at.Z);
            sapi.World.SpawnEntity(e);
            lastPos = at;
            return "spawned entity " + e.EntityId + " at " + P(at);
        }

        /// <summary>
        /// Puts the bot at a map column (from the admin panel): spawns it there, or moves it if it is already
        /// in the world. It stands on the ground of that column (not on tree tops); the place is loaded first,
        /// so the answer may come a few seconds later.
        /// </summary>
        void PlaceOrder(string id, JObject o, int attempt)
        {
            try
            {
                if (o["x"] == null || o["z"] == null) throw new TaskFail("place where? x and z");
                int bx = (int)Math.Floor((double)o["x"]), bz = (int)Math.Floor((double)o["z"]);
                if (LoadArea(bx - 32, bz - 32, bx + 32, bz + 32) > 0)
                {
                    if (attempt == 0) Emit(TaskEv(id, "place", "progress", "loading that place"));
                    if (attempt >= 60) throw new TaskFail("that place did not load");
                    sapi.Event.RegisterCallback(dt => PlaceOrder(id, o, attempt + 1), 250);
                    return;
                }
                int gy;
                Classify(bx, bz, out gy);
                if (gy <= 0) gy = sapi.World.BlockAccessor.GetRainMapHeightAt(bx, bz);
                var at = new Vec3d(bx + 0.5, gy + 1, bz + 0.5);
                string msg;
                if (bot != null && bot.Alive)
                {
                    StopAll("moved by the admin panel");
                    StopStroll();
                    OwnJump();
                    bot.TeleportToDouble(at.X, at.Y, at.Z);
                    anchor = at.Clone();                // strolls around its new place (when it has no zone)
                    lastPos = at;
                    msg = "moved to " + P(at);
                }
                else msg = SpawnAt(at, 0f);
                WriteState(0);                  // the panel reads it as soon as it sees the answer
                Emit(TaskEv(id, "place", "ok", msg));
            }
            catch (TaskFail f)
            {
                Emit(TaskEv(id, "place", "failed", f.Message));
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] place failed: " + e);
                Emit(TaskEv(id, "place", "failed", "error: " + e.Message));
            }
        }

        /// <summary>
        /// Takes the body out of the world. keep (the panel's "remove from the world"): its bag, worn backpacks, clothes,
        /// hands, satiety and health stay with it (in the bot's memory, in the savegame) and come back when it is placed
        /// again, as a player's things do over a log out. Not kept (the bot leaves the list for good): all on the ground.
        /// </summary>
        string Despawn(bool keep = true)
        {
            if (bot == null) return "not in the world";
            StopAll("despawned");
            if (keep)
            {
                SaveBag();
                keptThings = KeepThings();
            }
            else DropEverything(true);
            Entity e = bot;
            lastPos = e.ServerPos.XYZ;
            bot = null;                         // the entity leaves on the next tick; the state says so right away
            e.Die(EnumDespawnReason.Removed);
            botId = -1;                         // no body anywhere now (not one waiting in an unloaded chunk)
            SaveMemory();
            WriteState(0);
            return keep ? "removed; its things stay with it and come back when it is placed again" : "removed, its things are on the ground";
        }

        /// <summary>Out of the world with its things (they come back with it).</summary>
        internal bool HoldsThings => keptThings != null && bot == null;

        /// <summary>
        /// Leaving the list while out of the world with its things: it comes back where it was last, and the manager takes
        /// it away again as soon as the body is in (BotManager.OnEntityAppears, Removing), its things on the ground there.
        /// </summary>
        internal void ComeBackToGo(int attempt = 0)
        {
            if (bot != null || keptThings == null || lastPos == null) return;
            int bx = (int)Math.Floor(lastPos.X), bz = (int)Math.Floor(lastPos.Z);
            if (LoadArea(bx - 32, bz - 32, bx + 32, bz + 32) > 0)
            {
                if (attempt < 120) sapi.Event.RegisterCallback(dt => ComeBackToGo(attempt + 1), 250);
                else Log("the place it was last at did not load; its things stay with it");
                return;
            }
            Log("comes back to " + P(lastPos) + " to leave its things there");
            SpawnAt(lastPos.Clone(), 0f);
        }

        JObject keptThings;     // the bot's things while it is out of the world (in its memory, in the savegame)
        JObject restoring;      // the things a new body gets back once the game has set it up

        JObject KeepThings()
        {
            var k = new JObject();
            System.Func<InventoryBase, string> pack = inv =>
            {
                var t = new TreeAttribute();
                inv.ToTreeAttributes(t);
                return Convert.ToBase64String(t.ToBytes());
            };
            if (bag != null) k["bag"] = pack(bag);
            if (packs != null) k["packs"] = pack(packs);
            var gear = GearInventory() as InventoryBase;
            if (gear != null) k["gear"] = pack(gear);
            if (bot.Attributes.HasAttribute("claudebotSpawn")) k["spawn"] = Convert.ToBase64String(((TreeAttribute)bot.Attributes.GetTreeAttribute("claudebotSpawn")).ToBytes());
            EntityBehaviorHunger h = Hunger;
            if (h != null) k["sat"] = h.Saturation;
            ITreeAttribute health = bot.WatchedAttributes.GetTreeAttribute("health");
            if (health != null) k["hp"] = health.GetFloat("currenthealth");
            return k;
        }

        /// <summary>A new body after the game's spawn (its starter sword and armor): the kept clothes, backpacks and hands.</summary>
        void RestoreThings()
        {
            JObject k = restoring;
            restoring = null;
            if (bot == null || k == null) return;
            var gear = GearInventory() as InventoryBase;
            if (gear != null && k["gear"] != null)
            {
                for (int i = 0; i < gear.Count; i++)
                {
                    gear[i].Itemstack = null;
                    gear[i].MarkDirty();
                }
                gear.FromTreeAttributes(TreeAttribute.CreateFromBytes(Convert.FromBase64String((string)k["gear"])));
                for (int i = 0; i < gear.Count; i++) gear[i].MarkDirty();
            }
            SyncGear();
            ApplyLook();
            EntityBehaviorHunger h = Hunger;
            if (h != null && k["sat"] != null) h.Saturation = (float)k["sat"];
            ITreeAttribute health = bot.WatchedAttributes.GetTreeAttribute("health");
            if (health != null && k["hp"] != null)
            {
                health.SetFloat("currenthealth", Math.Min((float)k["hp"], health.GetFloat("maxhealth")));
                bot.WatchedAttributes.MarkPathDirty("health");
            }
            ResizeBag();                    // now with its backpacks on: as many places as before
            SaveBag();
            bot.WatchedAttributes.MarkAllDirty();
            sapi.Event.RegisterCallback(dt => { if (bot != null) { SyncGear(); bot.WatchedAttributes.MarkAllDirty(); } }, 1500);
            SaveMemory();
            Log("back in the world with its things");
        }

        string Teleport(JObject o)
        {
            NeedBot();
            Vec3d to = TargetOf(o);
            int bx = (int)Math.Floor(to.X), bz = (int)Math.Floor(to.Z);
            if (LoadArea(bx - 32, bz - 32, bx + 32, bz + 32) > 0) throw new TaskFail("the place is not loaded; loading it now, try again in a few seconds");
            if (o["y"] == null && o["pos"] == null && o["player"] == null)
            {
                to.Y = sapi.World.BlockAccessor.GetRainMapHeightAt(bx, bz) + 1;    // TargetOf guessed before the area was loaded
            }
            StopAll("teleported");
            StopStroll();
            OwnJump();
            bot.TeleportToDouble(to.X, to.Y, to.Z);
            anchor = to.Clone();
            return "teleported to " + P(to);
        }

        string Rename(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) throw new TaskFail("which name?");
            botName = name.Trim();
            if (bot != null) bot.GetBehavior<EntityBehaviorNameTag>()?.SetName(botName);
            SaveMemory();
            def.Name = botName;
            mgr.Changed();
            RenameTab();
            return "now called " + botName;
        }

        /// <summary>Every time the bot entity appears (spawned or loaded with its chunk).</summary>
        void PrepareBody()
        {
            bot.AlwaysActive = true;            // keeps ticking with no player around
            bot.State = EnumEntityState.Active;
            bot.AllowDespawn = false;           // a death leaves the body to come back, as a player's (not saved: set every time)
            AttachHunger();
            KeepDeadOnLoad();           // dead for good stays dead, a restart between the death and its timer too (Permadeath.cs)
            if (!bot.Alive && !def.Dead) sapi.Event.RegisterCallback(dt => Respawn(), 10000);
            // The game's own pick-up puts things into the hands; the bot's own (AutoCollect) uses the bag.
            EntityBehavior collect = bot.GetBehavior("collectitems");
            if (collect != null) bot.RemoveBehavior(collect);
            LoadBag(restoring == null);
            // Back in the world with a worm grunter (crowbar, hacking spear) in the working hand: out of it before the body
            // ticks (Items.cs PlayerOnlyInHand; 20.10 live Ратибор).
            try { KeepWorkingHandSafe(); }
            catch (Exception e) { SenseFail("working hand", e); }
            bot.GetBehavior<EntityBehaviorNameTag>()?.SetName(botName);
            if (restoring == null && keptThings != null)
            {
                keptThings = null;      // a body of its own came in from the world: its things are in it
                SaveMemory();
            }
            if (restoring != null) sapi.Event.RegisterCallback(dt => RestoreThings(), 600);
            else if (!bot.Attributes.GetBool("claudebotDressed"))
            {
                // After the game's own OnEntitySpawn has handed out the bot's starter sword and armor.
                sapi.Event.RegisterCallback(dt => FirstDress(), 500);
            }
        }

        void FirstDress()
        {
            if (bot == null) return;
            IInventory gear = GearInventory();
            if (gear == null) return;
            for (int i = 0; i < gear.Count; i++)
            {
                if (gear[i].Empty) continue;
                gear[i].Itemstack = null;       // a free iron sword is not a fair start
                gear[i].MarkDirty();
            }
            foreach (string code in Outfit)
            {
                Item it = sapi.World.GetItem(new AssetLocation("game:" + code));
                if (it == null) continue;
                var st = new ItemStack(it);
                var probe = new DummySlot(st);
                for (int i = 0; i < gear.Count; i++)
                {
                    if (gear[i] == bot.RightHandItemSlot || gear[i] == bot.LeftHandItemSlot || !gear[i].Empty) continue;
                    if (!gear[i].CanHold(probe)) continue;
                    gear[i].Itemstack = st;
                    gear[i].MarkDirty();
                    break;
                }
            }
            SyncGear();
            ApplyLook();
            bot.Attributes.SetBool("claudebotDressed", true);
            bot.WatchedAttributes.MarkAllDirty();
            // Clients ran the spawn themselves and gave their copy the starter sword again: resend once more.
            sapi.Event.RegisterCallback(dt => { if (bot != null) { SyncGear(); bot.WatchedAttributes.MarkAllDirty(); } }, 1500);
            Log("dressed and styled");
        }

        void ApplyLook()
        {
            EntityBehaviorExtraSkinnable sk = bot.GetBehavior<EntityBehaviorExtraSkinnable>();
            if (sk == null) return;
            JObject look = def.Look ?? FirstLook();
            foreach (JProperty part in look.Properties())
            {
                if (part.Value.Type == JTokenType.String) sk.selectSkinPart(part.Name, (string)part.Value, false);
            }
            bot.WatchedAttributes.MarkPathDirty("skinConfig");
        }

        internal static JObject FirstLook()
        {
            var o = new JObject();
            for (int i = 0; i + 1 < Look.Length; i += 2) o[Look[i]] = Look[i + 1];
            return o;
        }

        /// <summary>A new look from the list (set from the admin panel): the body changes at once.</summary>
        internal void ApplyLookNow()
        {
            if (bot == null) return;
            ApplyLook();
            bot.WatchedAttributes.MarkAllDirty();
            MarkBotChunkModified();
        }

        void OnEntityDeath(Entity e, DamageSource source)
        {
            if (e != bot) return;
            if (def.Dead) return;       // dead for good already: a repeated death event changes nothing (Permadeath.cs)
            // Who saw it or heard it (Witness.cs): they are told, nobody else; dead.json keeps their ids (Permadeath.cs).
            deathWitnesses = null;
            try { deathWitnesses = mgr?.WitnessDeath(this, bot, source); }
            catch (Exception we) { Log("death witnesses: " + we.Message); }
            // A player's things stay where they died; the vanilla bot would take them into nothing.
            string why = source == null ? "?" : source.Type + (source.SourceEntity != null ? " by " + source.SourceEntity.Code.ToShortString() : "");
            StopAll("the bot died");
            FightDied();                // a fight on: ended with the death (Defense.cs)
            if (eatUntil > 0) { eatUntil = 0; eatingWas = null; }
            DropEverything();
            // Its spears and arrows thrown and lying near are its things too (23.10 «Рудный Ключ»: Ратмир's spear in the
            // ground where the doe killed him was not in what he went back for).
            var thrown = new Dictionary<string, int>();
            foreach (Entity t in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, 48, 24, x => x is IProjectile ip && x.Alive && ip.ProjectileStack != null
                && (myShots.Contains(x.EntityId) || x.WatchedAttributes.GetLong("firedBy", 0) == bot.EntityId)))
            {
                string c = CodeOf((t as IProjectile).ProjectileStack);
                int k;
                thrown.TryGetValue(c, out k);
                thrown[c] = k + 1;
            }
            if (DiesForGood(source, thrown.Count > 0 ? Summary(thrown) : null))
            {
                // Permadeath (Permadeath.cs): no word in the general chat — only witnesses would know (§8.7) — and no coming
                // back; its things lie where it fell for whoever comes upon them.
                Emit(Ev("bot", "msg", "the bot died for good (" + why + ") at " + P(bot.ServerPos.XYZ) + "; its things are on the ground"
                    + (thrown.Count > 0 ? "; thrown and lying near: " + Summary(thrown) : "") + "; permadeath: it does not come back"));
                return;
            }
            // The death screen (SpawnCamp.cs): back in 10 s, or later when the spawn is held or a storm rages.
            string waitWhy;
            int wait = DeathWait(source, bot.ServerPos.XYZ, out waitWhy);
            Emit(Ev("bot", "msg", "the bot died (" + why + ") at " + P(bot.ServerPos.XYZ) + "; its things are on the ground"
                + (thrown.Count > 0 ? "; thrown and lying near: " + Summary(thrown) + " (pickup there takes them too)" : "")
                + (waitStorm ? "; it waits for the storm to pass before it comes back (" + waitWhy + ")"
                   : "; it comes back in " + wait + " s" + (waitWhy != null ? " (" + waitWhy + ")" : ""))));
            string ru = source == null ? "" : source.Type == EnumDamageType.Hunger ? " от голода" : source.Type == EnumDamageType.Suffocation ? ": " + G("задохнулся", "задохнулась")
                : source.Source == EnumDamageSource.Fall ? ": " + G("разбился", "разбилась") : source.Source == EnumDamageSource.Drown ? ": " + G("утонул", "утонула")
                : source.SourceEntity != null ? ": " + G("убит", "убита") + " (" + source.SourceEntity.GetName() + ")" : "";
            sapi.SendMessageToGroup(GlobalConstants.GeneralChatGroup, Colored(Escape(botName + " " + G("погиб", "погибла") + ru + ". Вещи остались там, где " + G("он умер", "она умерла") + ".")), EnumChatType.Notification);
            sapi.Event.RegisterCallback(dt => Respawn(), wait * 1000);
        }

        // ---- the bag ----

        void LoadBag(bool resize = true)
        {
            ITreeAttribute t = bot.Attributes.GetTreeAttribute("claudebotBag");
            // As many places as were saved: the game reads back only as many slots as the inventory has, and the
            // places of worn backpacks come after the first 16.
            int saved = t == null ? 0 : t.GetInt("qslots");
            bag = new InventoryGeneric(Math.Max(BagSize, saved), "claudebot-bag", bot.EntityId.ToString(), sapi);
            if (t != null) bag.FromTreeAttributes(t);
            packs = new InventoryGeneric(2, "claudebot-packs", bot.EntityId.ToString(), sapi);
            ITreeAttribute pt = bot.Attributes.GetTreeAttribute("claudebotPacks");
            if (pt != null) packs.FromTreeAttributes(pt);
            if (resize) ResizeBag();    // worn backpacks add places (a body being restored: once they are on)
        }

        void SaveBag()
        {
            if (bot == null || bag == null) return;
            var t = new TreeAttribute();
            bag.ToTreeAttributes(t);
            bot.Attributes["claudebotBag"] = t;
            if (packs != null)
            {
                var pt = new TreeAttribute();
                packs.ToTreeAttributes(pt);
                bot.Attributes["claudebotPacks"] = pt;
            }
            MarkBotChunkModified();
        }

        /// <summary>The bot is saved with its chunk, and only when that chunk is marked as changed.</summary>
        void MarkBotChunkModified()
        {
            if (bot == null) return;
            IWorldChunk ch = sapi.World.BlockAccessor.GetChunkAtBlockPos(bot.Pos.AsBlockPos);
            if (ch != null) ch.MarkModified();
        }

        void DropEverything(bool withGear = false)
        {
            if (bot == null) return;
            Vec3d at = bot.ServerPos.XYZ.Add(0, 0.5, 0);
            if (withGear)
            {
                IInventory gear = GearInventory();
                if (gear != null)
                {
                    for (int i = 0; i < gear.Count; i++)
                    {
                        if (gear[i].Empty || gear[i] == bot.RightHandItemSlot || gear[i] == bot.LeftHandItemSlot) continue;
                        sapi.World.SpawnItemEntity(gear[i].TakeOutWhole(), at);
                        gear[i].MarkDirty();
                    }
                }
                if (packs != null)
                {
                    for (int i = 0; i < packs.Count; i++) if (!packs[i].Empty) sapi.World.SpawnItemEntity(packs[i].TakeOutWhole(), at);
                }
            }
            if (bag != null)
            {
                for (int i = 0; i < bag.Count; i++)
                {
                    if (bag[i].Empty) continue;
                    sapi.World.SpawnItemEntity(bag[i].TakeOutWhole(), at);
                }
                SaveBag();
            }
            foreach (ItemSlot hand in new[] { bot.RightHandItemSlot, bot.LeftHandItemSlot })
            {
                if (hand == null || hand.Empty) continue;
                sapi.World.SpawnItemEntity(hand.TakeOutWhole(), at);
                hand.MarkDirty();
            }
            SyncGear();
        }

        /// <summary>Like a player walking over things: what lies within reach goes into the bag.</summary>
        double collectNext;

        void AutoCollect()
        {
            if (Seconds < collectNext || bag == null) return;
            collectNext = Seconds + 0.25;
            Vec3d mid = bot.ServerPos.XYZ.Add(0, 0.9, 0);
            // Within reach (a step and a half), or a bit further what another bot has just thrown to this one;
            // not what a bot gave away to someone else or dropped on purpose.
            Entity[] near = sapi.World.GetEntitiesAround(mid, 3f, 1.5f, e => e is EntityItem && e.Alive && e.CanCollect(bot)
                && (HorizDist(e.ServerPos.XYZ, mid) <= 1.5 || mgr.GiftFrom(e, this) != null) && !mgr.LeftAlone(e, this)
                && !mgr.PlayersThing((EntityItem)e, bot));
            foreach (Entity e in near)
            {
                var ei = (EntityItem)e;
                ItemStack st = ei.Itemstack;
                if (st == null) continue;
                ClaudeBotSystem from = mgr.GiftFrom(e, this);
                if (from == null && SweepSkips(st)) continue;      // walked over: flowers and spare earth stay (Items.cs)
                // Loose earth lying about is not taken up by walking over it at all: a dig gathers its own (SweepUp), a
                // pickup takes it by name. 24.11 «Тест-100» e1: the soil a full bag left by the store («Сумка полна, склады
                // тоже — оставляю тут лишнее: земля ×23») went into the next passer's bag on his way — 360 pickups of soil
                // in one night between chores — and was left on the ground again, round and round.
                if (from == null && LooseEarth(st)) continue;
                int before = st.StackSize;
                ItemStack rest = PutInBag(st.Clone());
                int taken = before - (rest == null ? 0 : rest.StackSize);
                if (taken <= 0) continue;           // bag full
                ForestPicked(ei,CodeOf(st),taken);
                if (rest == null) ei.Die(EnumDespawnReason.PickedUp);
                else
                {
                    ei.Itemstack = rest;
                    ei.WatchedAttributes.MarkPathDirty("itemstack");
                }
                sapi.World.PlaySoundAt(CollectSound, bot, null, true, 16, 0.6f);
                if (job != null) Progress("picked up " + taken + " " + CodeOf(st));
                if (from != null) Emit(Ev("bot", "msg", "got " + taken + " " + CodeOf(st) + " from " + from.botName + "; " + CarriedText()));
            }
        }

        // ---- posture ----

        /// <summary>
        /// Turns the bot towards a point. Only the whole body turns: vanilla clients have no head control for
        /// non-player entities, and they tilt the whole model by pitch, so pitch stays 0.
        /// </summary>
        void FaceTowards(Vec3d target)
        {
            if (bot == null) return;
            double dx = target.X - bot.ServerPos.X, dz = target.Z - bot.ServerPos.Z;
            if (dx * dx + dz * dz < 0.0001) return;
            float yaw = (float)Math.Atan2(dx, dz);
            bot.ServerPos.Yaw = yaw;
            bot.BodyYaw = yaw;
            bot.ServerPos.Pitch = 0;
        }

        void ResetBody()
        {
            if (bot == null) return;
            bot.wppathTraverser.Stop();
            bot.linepathTraverser.Stop();
            EntityControls c = bot.ServerControls;
            c.LeftMouseDown = false;
            c.RightMouseDown = false;
            c.HandUse = EnumHandInteract.None;
            c.Sprint = false;
            c.Sneak = false;
            bot.Controls.Sprint = false;
            if (steering) ReleaseControls();
            foreach (string a in AdHocAnims) bot.AnimManager.StopAnimation(a);
        }

        // Animations the shape has but playerbot.json does not list: started with full metadata.
        static readonly string[] AdHocAnims = { "hoe", "smithingwide", "talk", "nod", "wave", "interactstatic", "pickaxe", "saw", "panning", "startfire", "pour",
            "shrug", "laugh", "cheer", "bow", "facepalm", "lookaround", "cry", "rage", "knap" };

        void PlayAnim(string code, float speed = 1f)
        {
            if (bot == null) return;
            bot.AnimManager.StartAnimation(new AnimationMetaData { Code = code, Animation = code, AnimationSpeed = speed }.Init());
        }

        void StopAnim(string code)
        {
            if (bot != null) bot.AnimManager.StopAnimation(code);
        }

        double idleNext;

        void IdleTick(float dt)
        {
            if (Seconds < idleNext) return;
            idleNext = Seconds + 0.5;
            KeepAttention();        // looks at the one it deals with; a player passing by is no reason to turn round
            LifeTick();             // with nothing to do: strolls about its zone (Idle.cs)
        }

        // ---- physics with nobody around ----

        // The server moves creatures only while a player is within tracking range (PhysicsManager skips
        // entities with IsTracked == 0). The bot should keep walking and working alone, so then its own
        // physics behaviour is stepped here, at the same fixed 30 steps per second, on the main thread
        // like the physics manager itself.
        EntityBehaviorControlledPhysics botPhysics;
        float physAccum;

        // The body's own time: what the game moves a body by in one tick, however late the tick — at most 0.4 s (the
        // game's PhysicsManager skips the rest; BotPhysics above stops at 0.5). A walk's «not moving», «no nearer» and
        // «too long» are measured by it, not by the clock on the wall: 15.11 «Проба» e120, ticks of 0.5–11 s, the bodies
        // went at a fifth of their pace and every walk was «caught on the way» (Лука, Марфа, Забава, Василиса at once),
        // its places made dear, the give to Ярополк 95 m off «took too long».
        double bodyTime;
        double BodySeconds => bodyTime;
        // When a tick last came late (over 0.5 s): the game's own walker (WaypointsTraverser) then gives up by the wall's clock.
        double lateTickAt = -100;
        bool TicksLate => Seconds - lateTickAt < 3;
        Vec3d lateMovePos;
        double lateMoveAt;
        static FieldInfo travStuckCounter;
        static bool travStuckLooked;

        /// <summary>
        /// The game's walker counts «stuck» by the ticks' dt (WaypointsTraverser.OnGameTick: no nearer its waypoint over
        /// 2 s, +30 each time, over 60 it stops and calls stuck): with ticks of 2 s every tick is such a check, and a body
        /// going on at a fifth of its pace from waypoint to waypoint came out «stuck» on the open plain (e120 sandbox, ticks
        /// of 2 s: «caught on the way» with nothing in the way, a step back, the place made dear). While the ticks come
        /// late and the body has gone 0.3 m within the last second of its own time, that count is let go each tick; a body
        /// that stands is left to it and to the walk's own looks (Skills.cs WalkPlain, by BodySeconds).
        /// </summary>
        void LateTickWalkerGuard()
        {
            if (bot == null || !TicksLate || bot.wppathTraverser == null) return;
            Vec3d p = bot.ServerPos.XYZ;
            if (lateMovePos == null || p.DistanceTo(lateMovePos) >= 0.3)
            {
                lateMovePos = p.Clone();
                lateMoveAt = BodySeconds;
            }
            if (!bot.wppathTraverser.Active) return;
            PastWaypoints(p);
            if (BodySeconds - lateMoveAt > 1.0) return;
            if (!travStuckLooked)
            {
                travStuckLooked = true;
                for (Type t = bot.wppathTraverser.GetType(); t != null && travStuckCounter == null; t = t.BaseType)
                    travStuckCounter = t.GetField("stuckCounter", BindingFlags.NonPublic | BindingFlags.Instance);
                if (travStuckCounter == null) Log("the game's walker has no stuckCounter: late ticks may still read as stuck");
            }
            try { travStuckCounter?.SetValue(bot.wppathTraverser, 0); }
            catch (Exception e) { travStuckCounter = null; Log("late-tick walker guard: " + e.Message); }
        }

        /// <summary>
        /// A late tick moves the body up to a metre at once, and the game's walker takes a waypoint only when the body stops
        /// within reach of it: a body carried past turned round for the one behind, overshot it again and trod on the spot
        /// (e120 sandbox, ticks of 2 s: «not 0.25 m on in 1.5 s», the walker on, the open plain). As a player walks on to the
        /// next mark once past one: each waypoint the body has gone past along the flat stretch to the next one (within
        /// 0.6 m of it sideways) is taken as reached. Steps up and down are left to the walker.
        /// </summary>
        void PastWaypoints(Vec3d p)
        {
            System.Collections.IList list;
            try { list = TraverserWay(); }
            catch { return; }
            if (list == null || traverserIndex == null) return;
            int i0 = (int)traverserIndex.GetValue(bot.wppathTraverser), i = i0;
            while (i >= 0 && i < list.Count - 1 && i - i0 < 4)
            {
                var a = list[i] as Vec3d;
                var b = list[i + 1] as Vec3d;
                if (a == null || b == null || Math.Abs(b.Y - a.Y) > 0.6 || Math.Abs(p.Y - a.Y) > 0.6) break;
                double sx = b.X - a.X, sz = b.Z - a.Z, sl = sx * sx + sz * sz;
                if (sl > 1e-4)
                {
                    double t = ((p.X - a.X) * sx + (p.Z - a.Z) * sz) / sl;     // how far along a → b
                    if (t <= 0) break;                                          // not past a yet
                    double f = Math.Min(t, 1), ox = p.X - (a.X + sx * f), oz = p.Z - (a.Z + sz * f);
                    if (ox * ox + oz * oz > 0.36) break;                         // off to the side of the way: not past it
                }
                i++;
            }
            if (i != i0) traverserIndex.SetValue(bot.wppathTraverser, i);
        }

        void BotPhysics(float dt)
        {
            if (bot == null || !bot.Alive || bot.IsTracked != 0)
            {
                physAccum = 0;
                return;
            }
            if (botPhysics == null || botPhysics.Entity != bot)
            {
                botPhysics = bot.GetBehavior<EntityBehaviorControlledPhysics>();
                if (botPhysics == null) return;
            }
            const float step = 1f / 30f;
            physAccum = Math.Min(physAccum + dt, 0.5f);
            bool first = true;
            while (physAccum >= step)
            {
                // A late tick runs up to 15 steps at once with the controls of before (07.11 «Брод» №52: the server's ticks of
                // 0.6–3 s, the walk went on 1.75 m blind each, off a hillside of drops): the edge's guards before every step.
                if (!first)
                {
                    DropStraight();
                    if (job != null || fight != null) EdgeGuard();
                }
                first = false;
                GuardCombatBackstep();
                botPhysics.OnPhysicsTick(step);
                botPhysics.AfterPhysicsTick(step);
                physAccum -= step;
            }
        }

        // ---- the world stays loaded around the bot ----

        /// <summary>Requests the chunk columns of an area (kept loaded); returns how many were not loaded yet.</summary>
        int LoadArea(int x1, int z1, int x2, int z2)
        {
            int cs = GlobalConstants.ChunkSize, missing = 0;
            for (int cx = (int)Math.Floor((double)x1 / cs); cx <= (int)Math.Floor((double)x2 / cs); cx++)
            {
                for (int cz = (int)Math.Floor((double)z1 / cs); cz <= (int)Math.Floor((double)z2 / cs); cz++)
                {
                    if (sapi.WorldManager.GetMapChunk(cx, cz) != null) continue;
                    missing++;
                    Keep(cx, cz);
                }
            }
            return missing;
        }

        // Columns this mod keeps loaded (2D chunk index -> column), released when the bot is far from them.
        readonly Dictionary<long, int[]> kept = new Dictionary<long, int[]>();
        // When a column was last asked for: a place a work loads to look at (a find, a scan 60 blocks off) stays loaded a
        // while even as the bot walks on — let go at the next chunk it entered, it was never there when asked again, and
        // «not loaded, ask again» went round for an hour (12.10: «проблемы с прогруженными участками»).
        readonly Dictionary<long, double> keptAt = new Dictionary<long, double>();
        const double KeepAskedSeconds = 180;
        int keptCx = int.MinValue, keptCz = int.MinValue;
        double keptSaveNext, keptReleaseNext;

        void Keep(int cx, int cz)
        {
            long key = sapi.WorldManager.MapChunkIndex2D(cx, cz);
            keptAt[key] = Seconds;
            if (kept.ContainsKey(key)) return;
            kept[key] = new[] { cx, cz };
            mgr.Hold(key, this);
            sapi.WorldManager.LoadChunkColumnPriority(cx, cz, new ChunkLoadOptions { KeepLoaded = true });
        }

        void KeepChunksAround(Vec3d pos)
        {
            int cs = GlobalConstants.ChunkSize;
            int cx = (int)Math.Floor(pos.X / cs), cz = (int)Math.Floor(pos.Z / cs);
            if (Seconds >= keptSaveNext)
            {
                keptSaveNext = Seconds + 20;
                MarkBotChunkModified();     // so the bot's position and bag are saved with the world
            }
            // Standing still, columns a far find asked for (up to 512 m, e150) are let go too once their time is over —
            // else a bot asking from one spot kept piling force-loaded columns up.
            if (cx == keptCx && cz == keptCz && Seconds < keptReleaseNext) return;
            keptReleaseNext = Seconds + 30;
            if (cx != keptCx || cz != keptCz)
            {
                MarkBotChunkModified();
                keptCx = cx;
                keptCz = cz;
                for (int dx = -1; dx <= 1; dx++)
                {
                    for (int dz = -1; dz <= 1; dz++) Keep(cx + dx, cz + dz);
                }
            }
            // Let go of columns the bot has left behind; the game unloads (and saves) them as usual.
            var release = new List<long>();
            foreach (var kv in kept)
            {
                if ((Math.Abs(kv.Value[0] - cx) > 2 || Math.Abs(kv.Value[1] - cz) > 2)
                    && !(keptAt.TryGetValue(kv.Key, out double asked) && Seconds - asked < KeepAskedSeconds)) release.Add(kv.Key);
            }
            foreach (long key in release)
            {
                kept.Remove(key);
                keptAt.Remove(key);
                if (mgr.Let(key, this)) ReleaseColumn(key);     // unless another bot still works there
            }
        }

        MethodInfo releaseMethod;

        void ReleaseColumn(long index2d)
        {
            try
            {
                if (releaseMethod == null)
                {
                    releaseMethod = sapi.World.GetType().GetMethod("RemoveChunkColumnFromForceLoadedList",
                        BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
                }
                if (releaseMethod != null) releaseMethod.Invoke(sapi.World, new object[] { index2d });
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot release a chunk column: " + e.Message);
            }
        }
    }
}
