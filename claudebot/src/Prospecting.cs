using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // ItemProspectingPick.OnBlockBrokenWith casts to EntityPlayer. Mirror only that player-dependent bridge.
        IEnumerable<object> ProspectSkill(JObject o)
        {
            BlockPos pos = MinePos(o["pos"]);
            string mode = (string)o["mode"] ?? "density";
            if (mode != "density" && mode != "node") throw new TaskFail("prospect: density or node");
            int radius;
            int.TryParse(sapi.World.Config.GetString("propickNodeSearchRadius", "0"), out radius);
            if (mode == "node" && (radius <= 0 || radius > 16)) throw new TaskFail("prospect: node mode disabled or unsupported radius");
            var ba = sapi.World.BlockAccessor;
            Block block = ba.GetBlock(pos);
            // What the block is, said (e473, 23.10 22:34 live: «need a natural propickable rock» by a block the look had not
            // called rock, and the hint after it sent Горазд to his bag for a missing tool).
            if (block.Attributes == null || !block.Attributes["propickable"].AsBool(false) || !MineNatural(block))
                throw new TaskFail("prospect: " + P(pos) + " is " + (block.Id == 0 ? "air" : block.Code?.Path ?? "?")
                    + ", not a natural rock the pick reads (rock-, ore- or halite- of the ground itself)");
            if (mode == "node")
                for (int x=-radius; x<=radius; x++) for (int y=-radius; y<=radius; y++) for (int z=-radius; z<=radius; z++)
                    if (ba.GetChunkAtBlockPos(pos.AddCopy(x,y,z)) == null) throw new TaskFail("prospect: node cube not loaded");
            int cost = mode == "node" ? 2 : 1;
            if (!Equip(st => st.Collectible is ItemProspectingPick && st.Collectible.ToolTier >= block.RequiredMiningTier
                && st.Collectible.GetRemainingDurability(st) > cost)) throw new TaskFail("prospect: need a carried prospecting pick");
            ItemSlot hand = bot.RightHandItemSlot;
            var tool = hand.Itemstack.Collectible;
            HoldTorch();        // in the dark a lit torch in hand is light enough (18.10), never a refusal
            System.Func<string> guard = () =>
            {
                if (!CanHit(pos)) return "prospect: target not visible within reach" + ProbeOutOfReach(pos);
                var at = bot.ServerPos.AsBlockPos;
                if (at.X == pos.X && at.Z == pos.Z && pos.Y < at.Y)
                    return "prospect: never sample below own feet (stand beside it, its face open to me; rock under the soil: "
                        + "probepit pos=[" + pos.X + "," + pos.Z + "] digs a stair to it and samples it from its galleries)";
                if (ba.GetBlock(pos).Id != block.Id) return "prospect: sample changed";
                return MineBodyRisk() ?? MineProtected(pos) ?? MineHazard(pos,true);
            };
            string why = guard();
            if (why != null) throw new TaskFail(why);
            var sel = new BlockSelection { Position=pos.Copy(), Face=FaceTowardsBot(pos, bot.ServerPos.XYZ), HitPosition=new Vec3d(.5,.5,.5) };
            float resistance = block.GetResistance(ba,pos);
            float total = resistance / Math.Max(.1f, MiningSpeedOf(hand,sel,block)) * cost;
            if (total > 60) throw new TaskFail("prospect: tool too slow");
            double until = Seconds + total, sound = 0;
            try
            {
                bot.ServerControls.LeftMouseDown = true;
                while (Seconds < until)
                {
                    FaceTowards(MidOf(pos));
                    if (Seconds >= sound)
                    {
                        sound = Seconds + .4;
                        ba.DamageBlock(pos,sel.Face,resistance * .4f / total);
                        sapi.World.PlaySoundAt(PickHitSound,pos.X+.5,pos.Y+.5,pos.Z+.5,null,true,24,.8f);
                    }
                    yield return .1;
                }
            }
            finally { if (bot != null) bot.ServerControls.LeftMouseDown = false; }
            why = guard();
            if (why != null) throw new TaskFail(why);
            hand.Itemstack.Attributes.SetInt("toolMode", mode == "node" ? 1 : 0);
            block.OnBlockBroken(sapi.World,pos,null,0); // Samples do not drop rock/ore, exactly as the game's pick.
            // Charge even if a later worldgen/reporting operation fails after the real sample was broken.
            tool.DamageItem(sapi.World,bot,hand,cost);
            hand.MarkDirty(); SaveBag(); SyncGear();
            foreach (object s in LooseAfter(pos)) yield return s;       // gravel or snow over the sample comes down (Loose.cs)
            JObject result = new JObject { ["mode"]=mode, ["pos"]=new JArray(pos.X,pos.Y,pos.Z), ["cost"]=cost };
            if (mode == "node")
            {
                var counts = new Dictionary<string,int>();
                for (int x=-radius; x<=radius; x++) for (int y=-radius; y<=radius; y++) for (int z=-radius; z<=radius; z++)
                {
                    Block b = ba.GetBlock(pos.AddCopy(x,y,z));
                    if (b.BlockMaterial != EnumBlockMaterial.Ore || !b.Variant.ContainsKey("type")) continue;
                    string code = b.Variant["type"];
                    int n; counts.TryGetValue(code,out n); counts[code]=n+1;
                }
                var rows = new JArray();
                foreach (var row in counts)
                    rows.Add(new JObject { ["ore"]=row.Key, ["amount"]= row.Value<10 ? "trace" : row.Value<20 ? "small" : row.Value<40 ? "medium" : row.Value<80 ? "large" : row.Value<160 ? "verylarge" : "huge" });
                result["radius"]=radius;
                result["readings"]=rows; // Never return block coordinates or exact counts.
            }
            else
            {
                var attr = hand.Itemstack.Attributes["probePositions"] as IntArrayAttribute;
                if (attr == null || attr.value == null) hand.Itemstack.Attributes["probePositions"] = attr = new IntArrayAttribute(new int[0]);
                attr.AddInt(pos.X,pos.Y,pos.Z);
                float remaining=2;
                int[] values=attr.value;
                for (int i=0;i+3<values.Length;i+=3)
                {
                    float nearest=99;
                    for (int j=i+3;j<values.Length;j+=3)
                    {
                        int dx=values[i]-values[j],dy=values[i+1]-values[j+1],dz=values[i+2]-values[j+2];
                        nearest=Math.Min(nearest,GameMath.Sqrt(dx*dx+dy*dy+dz*dz));
                    }
                    if (nearest>20) { attr.value=new[]{pos.X,pos.Y,pos.Z}; remaining=2; result["reset"]=true; break; }
                    remaining-=GameMath.Clamp(nearest*nearest,3,16)/16;
                }
                result["samplesNeeded"]=(int)Math.Ceiling(Math.Max(0,remaining));
                if (remaining<=0)
                {
                    var origin=new BlockPos(values[0],values[1],values[2],0);
                    var method=typeof(ItemProspectingPick).GetMethod("GenProbeResults",BindingFlags.Instance|BindingFlags.NonPublic);
                    var reading=method.Invoke(tool,new object[]{sapi.World,origin});
                    if (reading==null) throw new TaskFail("prospect: worldgen reading unavailable");
                    var ws=typeof(ItemProspectingPick).GetField("ppws",BindingFlags.Instance|BindingFlags.NonPublic).GetValue(tool);
                    var pages=ws.GetType().GetField("pageCodes").GetValue(ws);
                    result["text"]=(string)reading.GetType().GetMethod("ToHumanReadable").Invoke(reading,new object[]{"ru",pages});
                    result["origin"]=new JArray(origin.X,origin.Y,origin.Z);
                    attr.value=new int[0];
                }
            }
            hand.MarkDirty(); SaveBag(); SyncGear();
            job.Status="prospect " + result.ToString(Formatting.None);
        }

        /// <summary>Why a rock is not to be hit from here, as a player sees it: how far it is from the eyes, whether any face
        /// of it is open at all, and the way to a rock under the soil (e473/e474, 23.10 22:20–22:30 live: Горазд sent the
        /// pick three times to shale 8 blocks under him and to one shut in at the bottom of his own pit, each time only
        /// «not visible within reach»).</summary>
        string ProbeOutOfReach(BlockPos pos)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int open = 0;
            foreach (BlockFacing f in BlockFacing.ALLFACES)
                if (!FullCube(ba.GetBlock(pos.AddCopy(f), BlockLayersAccess.Solid))) open++;
            double d = EyeAt(bot.ServerPos.XYZ).DistanceTo(new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5));
            int below = (int)Math.Floor(bot.ServerPos.Y + 0.01) - pos.Y;
            string station = "probepit pos=[" + pos.X + "," + pos.Z + "] digs a stair to the rock there and samples it from its galleries";
            if (open == 0) return " (" + P(pos) + " is shut in, no face of it open: rock under the ground — " + station + ")";
            string far = d > Reach ? string.Format("{0:0.#} m from my eyes, reach {1:0.#}", d, Reach) : "something stands between it and my eyes";
            return " (" + far + (below > 2 ? ", " + below + " below my feet" : "") + ": stand where its open face is within reach"
                + (below > 2 ? "; or " + station : "") + ")";
        }
    }
}
