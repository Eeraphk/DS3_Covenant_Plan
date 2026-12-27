using System;
using System.IO;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Linq;
using System.Text;
using System.Threading;

namespace EmberAtlas
{
    internal sealed class Character
    {
        public int Index, Level, Journey, Unrecognized;
        public string Name;
        public readonly Dictionary<int,HashSet<string>> Owned = new Dictionary<int,HashSet<string>>();
        public readonly Dictionary<int,string> Past = new Dictionary<int,string>();
        public readonly HashSet<string> Uncertain = new HashSet<string>();
        public readonly HashSet<int> UnclearItems = new HashSet<int>();
        // Keep exact physical IDs for exchanges. Equipped slots and shortcuts are views
        // onto the inventory, and a reinforced copy cannot substitute for a +0 item.
        public readonly Dictionary<int,Supply> SupplyCounts = new Dictionary<int,Supply>();
        public bool KeysUncertain;
        public bool HistoryReadable;
        public bool? WatchersDefeated;
        public readonly JourneyFacts Facts=new JourneyFacts();
        public uint AccountId;
        public SteamProgress Steam;
        public readonly Dictionary<uint, int> Instances = new Dictionary<uint,int>();
        public string Label => string.Format("{0:00}   {1}  ·  Lv.{2}  ·  {3}",Index+1,Name,Level,
            Journey==0 ? "周目待核对" : Journey>=8 ? "8 周目起" : Journey+" 周目");
        public void Add(int id, string detail)
        {
            HashSet<string> info;
            if (!Owned.TryGetValue(id, out info)) Owned[id] = info = new HashSet<string>();
            info.Add(detail);
        }
    }

    // PC vanilla BND4 only. Offsets below include the decrypted four-byte length.
    // No file I/O in this component. The caller supplies bytes from a verified copy.
    internal static class Reader
    {
        public const int SaveSize = 9307472;
        private static readonly byte[] PcKey = {0xfd,0x46,0x4d,0x69,0x5e,0x69,0xa3,0x9a,
                                                0x10,0xe3,0x19,0xa7,0xac,0xe8,0xb7,0xfa};
        private static readonly UnicodeEncoding Unicode = new UnicodeEncoding(false,false,true);
        static void Require(bool ok, string reason)
        {
            if (!ok) throw new InvalidDataException(reason);
        }
        static int Int(byte[] b, int p)
        {
            Require(p >= 0 && p <= b.Length-4, "存档区域超出范围，请核对游戏版本。");
            return BitConverter.ToInt32(b,p);
        }
        static string PlayerName(byte[] bytes, int pos)
        {
            var name = Unicode.GetString(bytes,pos,32).Split('\0')[0];
            Require(!String.IsNullOrWhiteSpace(name) && !name.Any(char.IsControl), "角色名称格式异常。");
            return name;
        }

        static int[] DirectoryOffsets(byte[] data)
        {
            Require(data.Length == SaveSize && Int(data,0)==0x34444e42 && Int(data,12)==12 &&
                Int(data,16)==64 && Int(data,32)==32 && Int(data,40)==768 && data[48]==1 &&
                Encoding.ASCII.GetString(data,24,8)=="00000001","请选择原版 PC 的 DS30000.sl2，文件格式或大小不匹配。");
            int offset = 768;
            var offsets = new int[12];
            using (var checksum = MD5.Create()) // format-defined block checksum, not the backup hash
            for (int i=0; i<12; i++)
            {
                int entry = 64+i*32, size = i<10 ? 786480 : i==10 ? 393264 : 1048640;
                int name = Int(data,entry+20);
                Require(Int(data,entry)==80 && Int(data,entry+4)==-1 &&
                    BitConverter.ToInt64(data,entry+8)==size && Int(data,entry+16)==offset &&
                    name>=448 && name<=742 && Unicode.GetString(data,name,26)=="USER_DATA"+i.ToString("000")+"\0",
                    "存档目录与原版格式不符，未继续解析。");
                var expected = checksum.ComputeHash(data,offset+16,size-16);
                for(int k=0; k<16; k++) Require(expected[k]==data[offset+k],"存档分块校验失败，未生成收集结果。");
                offsets[i]=offset;
                offset+=size;
            }
            return offsets;
        }
        static byte[] Decrypt(byte[] data, int offset, int length)
        {
            using (var aes=Aes.Create())
            {
                aes.Mode=CipherMode.CBC; aes.Padding=PaddingMode.PKCS7;
                byte[] iv = new byte[16];
                Buffer.BlockCopy(data,offset+16,iv,0,16);
                using(var dec=aes.CreateDecryptor(PcKey,iv))
                {
                    var bytes=dec.TransformFinalBlock(data,offset+32,length+16);
                    Require(bytes.Length==length+4 && Int(bytes,0)==length,"存档块长度不匹配。");
                    return bytes;
                }
            }
        }

        public static List<Character> Read(byte[] data, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            var offsets=DirectoryOffsets(data);
            var players = new List<Character>();
            byte[] menu=Decrypt(data,offsets[10],393216);
            try
            {
                Require(Int(menu,4)==39,"暂不支持该存档版本，请使用原版最新 PC 存档。");
                for(int i=0;i<10;i++)
                {
                    token.ThrowIfCancellationRequested();
                    int used=menu[0x1098+i];
                    if (used==0) continue;
                    Require(used==1,"无法确认已使用的角色栏位。");
                    int roster=0x10a2+i*554;
                    var player = new Character {Index=i,Name=PlayerName(menu,roster),Level=Int(menu,roster+34),
                        AccountId=BitConverter.ToUInt32(menu,8)};
                    var slot=Decrypt(data,offsets[i],786432);
                    try { ReadSlot(slot,player); }
                    finally { Array.Clear(slot,0,slot.Length); }
                    players.Add(player);
                }
            }
            finally { Array.Clear(menu,0,menu.Length); }
            Require(players.Count>0,"没有找到已建立的角色。");
            return players;
        }

        static int VariableLength(byte[] b,int counter,int unit)
        {
            int n=Int(b,counter);
            Require(n>=0 && n<=16384 && n<=(b.Length-counter-4)/unit,"存档中的可变列表长度异常。");
            return counter+4+n*unit;
        }
        internal static void ReadSlot(byte[] b,Character player)
        {
            Require(Int(b,4)==98,"该角色的存档版本未经验证。");
            int stats=0x70;
            var ga = new Dictionary<uint,int>();
            for(int j=0; j<6144; j++)
            {
                uint handle=(uint)Int(b,stats);
                bool instance=(handle >> 28)==8 || (handle >> 28)==9;
                if (instance)
                {
                    Require(!ga.ContainsKey(handle),"装备索引有重复记录。");
                    ga[handle]=Int(b,stats+4);
                }
                stats+=instance ? 60 : 8;
            }
            Require(PlayerName(b,stats+120)==player.Name && Int(b,stats+96)==player.Level &&
                player.Level>=1 && player.Level<=802,"角色摘要与实际内容不一致，未合并不同角色。");
            int inventory=stats+0x31c;
            int box=VariableLength(b,inventory+0x8924,8)+0x190;
            int gestures=box+0x880c;
            int regionsEnd=VariableLength(b,gestures+0xa4,4);
            ReadItems(b,inventory,"背包",player,ga);
            ReadItems(b,box,"仓库",player,ga);
            ReadKeys(b,inventory+0x7800,player);
            ReadEquipped(b,stats,player,ga);
            ReadShortcuts(b,inventory+0x880c,player);
            ReadGestures(b,gestures,player);
            History(b,regionsEnd,player);
        }

        static void ReadItems(byte[] b,int start,string location,Character player,Dictionary<uint,int> ga)
        {
            // Walk every physical slot, including holes. The counters alone can be stale.
            int occupied=0;
            for (int j=0;j<1920;j++)
            {
                int p=start+16*j;
                uint handle=(uint)Int(b,p);
                if (handle==0) continue;
                occupied++;
                int id=Int(b,p+4), qty=Int(b,p+8);
                if (handle==0xb0ffffff) continue; // engine placeholder
                uint type=handle>>28;
                int category = type==11 ? 4 : (int)type-8;
                Require(type>=8 && type<=11 && (id>>28)==category && qty>=0 && qty<1000000,
                        "背包或仓库结构异常，未使用不完整的清单。");
                if (qty==0) continue;
                if (type==8 || type==9)
                {
                    int actual;
                    Require(ga.TryGetValue(handle,out actual) && actual==id,"装备索引不匹配，可能使用了不同的存档版本。");
                    player.Instances[handle]=id;
                }
                else Require((handle&0xfffffff)==(id&0xfffffff),"道具编号与索引不符。");
                if (location=="仓库" && (Int(b,p+12)&0xfff)<0x80)
                {
                    // The game cannot display an invalid box index.
                    player.UnclearItems.Add(Canonical(id));
                    continue;
                }
                Note(player,id,location,qty);
            }
            // Key goods follow the common slots and use an independent counter.
            Require(Int(b,start-4)==occupied+(location=="背包" ? 2 : 0),
                "背包或仓库记录数不符，无法确认收集进度。");
        }

        internal static void ReadKeys(byte[] b,int counter,Character player)
        {
            int expected=Int(b,counter);
            var keys=new List<Tuple<int,int>>();
            int occupied=0;
            for(int j=0;j<128;j++)
            {
                int p=counter+4+j*16;
                uint handle=(uint)Int(b,p);
                if (handle==0) continue;
                int id=Int(b,p+4), qty=Int(b,p+8);
                if (handle>>28!=11 || (id>>28)!=4 || (handle&0xfffffff)!=(id&0xfffffff) ||
                    qty<0 || qty>999999)
                {
                    player.KeysUncertain=true;
                    return;
                }
                occupied++;
                if(qty>0) keys.Add(Tuple.Create(id,qty));
            }
            if (expected!=occupied) { player.KeysUncertain=true; return; }
            foreach(var key in keys) Note(player,key.Item1,"贵重物品",key.Item2);
        }

        // Shortcuts can persist after consumption. Only annotate confirmed items.
        static void ReadShortcuts(byte[] b,int start,Character player)
        {
            for (int i=0;i<14;i++)
            {
                int raw=Int(b,start+i*8);
                if (raw<=0 || Int(b,start+i*8+4)!=-1) continue;
                int n=raw&0xfffffff;
                if(n>=1200000 && n<3800000) AnnotateHeld(player,0x40000000+n,"已记忆");
            }
            int quick=start+14*8+4;
            for(int j=0;j<16;j++)
            {
                uint handle=(uint)Int(b,quick+j*8+(j<10?0:4));
                if (handle>>28!=11) continue;
                int n=(int)(handle&0xfffffff);
                AnnotateHeld(player,Canonical(0x40000000+n),j<10?"快捷栏":"随身栏");
            }
        }
        static void AnnotateHeld(Character player,int id,string label)
        {
            HashSet<string> evidence;
            if(player.Owned.TryGetValue(id,out evidence) && evidence.Any(e=>e.StartsWith("背包")))
                player.Add(id,label);
        }

        static void ReadEquipped(byte[] b,int stats,Character player,Dictionary<uint,int> ga)
        {
            for(int j=0;j<22;j++)
            {
                if (j>=6 && j<10)
                {
                    int ammo=Int(b,stats+612+j*4);
                    if(ammo>=400000 && ammo<=404600) AnnotateHeld(player,ammo,"已装备");
                    continue;
                }
                if (j==10 || j==11 || j==16) continue;
                var h=(uint)Int(b,stats+700+j*4);
                if (h==0 || h==UInt32.MaxValue) continue;
                int actual;
                if (j>=17) actual=0x20000000+(int)(h&0xfffffff);
                else Require(ga.TryGetValue(h,out actual),"无法确认当前装备。");
                Require((actual&0xfffffff)==Int(b,stats+612+j*4),"已装备物品与装备表不符。");
                Note(player,actual,"已装备");
            }
        }

        private static readonly string[] Infusions = {
            "","厚重","锋利","熟练","愚人","结晶","火焰","混沌","雷电","幽邃","暗","毒","血","粗制","祝福","游魂"
        };
        static int Canonical(int raw)
        {
            // Keep the existing catalog key for saved goals, icons and route links.
            if (raw==0x12656740) return 0x14a62f80; // Thief Mask
            // Two consecutive item IDs for each reinforcement level, +0..+10.
            if (raw>=0x40000000+150 && raw<=0x40000000+171) return 0x40000000+150;
            if (raw>=0x40000000+190 && raw<=0x40000000+211) return 0x40000000+190;
            return raw>=1000000 && raw>>28==0 ? raw-raw%10000 : raw;
        }
        internal static void Note(Character player,int raw,string location,int quantity=1)
        {
            if (raw<1000000 && (raw<400000 || raw>404600)) return;
            // Engine records for the blood message animation and bare body parts.
            if (raw==0x40000000+94 || (raw>=0x10000000+900000 && raw<=0x10000000+903000 &&
                (raw-0x10000000)%1000==0)) return;
            int id=Canonical(raw);
            bool physical=location=="背包" || location=="仓库" || location=="贵重物品";
            if(physical)
            {
                if(!player.SupplyCounts.TryGetValue(raw,out var count))
                    player.SupplyCounts[raw]=count=new Supply();
                if(location=="仓库") count.Box=checked(count.Box+quantity);
                else count.Bag=checked(count.Bag+quantity);
            }
            if(physical && raw>>28==4)
                player.Facts.Goods[id]=checked(player.Facts.Quantity(id)+quantity);
            if (raw>=1000000 && raw>>28==0)
            {
                int variant=raw%10000, infusion=variant/100, level=variant%100;
                if (level>10 || infusion>=Infusions.Length)
                { player.Unrecognized++; player.UnclearItems.Add(id); return; }
                if (infusion>0) player.Facts.Infusions.Add(Infusions[infusion]);
                if (level==10) player.Facts.MaxWeapon=true;
                if (infusion>0) location+=" · "+Infusions[infusion];
                if (level>0) location+=" +"+level;
            }
            else if(id==0x40000000+150 || id==0x40000000+190)
            {
                player.Facts.EstusLevel=Math.Max(player.Facts.EstusLevel,(raw-id)/2);
                location+=" +"+((raw-id)/2);
            }
            else if(quantity>1 || raw>>28==4 && Offering.IsMaterial(raw)) location+=" ×"+quantity;
            player.Add(id,location);
        }
        internal static void ReadGestures(byte[] b,int start,Character player)
        {
            for(int i=0;i<41;i++)
            {
                int row=Int(b,start+4*i);
                if ((row>>16)!=i || (row&65534)!=2*(i+1))
                { player.Uncertain.Add("肢体动作"); return; }
            }
            // Save rows follow the collection menu, not the animation/AI index.
            for(int i=0;i<33;i++)
                if ((Int(b,start+i*4)&1)!=0) player.Add(0x60000000+i,"动作已解锁");
        }
        private static void History(byte[] b,int regionsEnd,Character player)
        {
            // One slot can retain old bytes beyond the section directory. Never
            // search those bytes, or rely on a density heuristic by itself.
            int lap=Int(b,0x30), size=Int(b,0x34);
            int section=Int(b,0x38), length=Int(b,0x3c);
            if (lap!=regionsEnd+0x8a || size!=8 || lap>b.Length-size || Int(b,lap)!=0) return;
            int cycle=Int(b,lap+4);
            if (cycle<0 || cycle>7) return;
            player.Journey=cycle+1;
            if (section!=regionsEnd+0xcb7 || length<4+91*1280 || section>b.Length-length ||
                section+length!=Int(b,0x40) || Int(b,0x10)!=0x6c ||
                Int(b,0x14)!=section-0x6c) return;
            int flags=section+4;
            // Require the matching lap flag set by the base game (50..56).
            if (!Reward.Flag(0,50+Math.Min(6,cycle),0,"").IsSet(b,flags)) return;
            int set=0;
            for(int i=0;i<32768;i++)
                for(int v=b[flags+i]; v>0; v&=v-1) set++;
            if (set==0 || set>2621) return;
            player.HistoryReadable=true;
            // Only give time-sensitive advice if both the boss and the
            // corresponding lot agree for this journey (13300800 / 50002100).
            bool defeated=Reward.Flag(9,800,0,"").IsSet(b,flags);
            if (defeated==Reward.Flag(67,2100,0,"").IsSet(b,flags))
                player.WatchersDefeated=defeated;
            player.Facts.ReadEvents(b,flags);
            foreach (var reward in Rewards.Known)
                if (reward.IsSet(b,flags))
                    player.Past[reward.Id]=reward.Source;
        }
    }
}
