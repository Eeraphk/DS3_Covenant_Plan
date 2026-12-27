using System;
using System.IO;
using System.Linq;
using System.Text;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        // Synthetic KeyValues. DS3 skips bit 1 in the first group.
        static byte[] SteamFixture(bool schema,uint pending=0)
        {
            using(var stream=new MemoryStream())
            using(var w=new BinaryWriter(stream))
            {
                void Word(string s) { w.Write(Encoding.UTF8.GetBytes(s)); w.Write((byte)0); }
                void Open(string key) { w.Write((byte)0);Word(key); }
                void Close()=>w.Write((byte)8);
                void Number(string key,uint value) { w.Write((byte)2);Word(key);w.Write(value); }
                void Text(string key,string value) { w.Write((byte)1);Word(key);Word(value); }
                Open(schema?"374320":"cache");
                if(schema) Open("stats"); else Number("PendingChanges",pending);
                for(int g=1;g<=2;g++)
                {
                    Open(g.ToString());
                    if(schema)
                    {
                        Text("type","ACHIEVEMENTS");
                        Open("bits");
                        for(int i=g==1?0:31;i<(g==1?31:43);i++)
                        {
                            Open((i==0?0:g==1?i+1:i-31).ToString());
                            Text("name","ACH"+i.ToString("00"));Close();
                        }
                        Close();
                    }
                    else Number("data",g==1?0xffff07f4u:0xfffu);
                    Close();
                }
                if(schema) Close();
                Close();Close();
                return stream.ToArray();
            }
        }
        static SteamProgress ExampleSteam()=>SteamProgress.Decode(SteamFixture(true),SteamFixture(false));
        static void ProgressTests(Itinerary book)
        {
            var cache=ExampleSteam();
            Check(cache.Unlocked.Count==36 && book.Trophies.Where(t=>!cache.Unlocked.Contains(t.Id)).Select(t=>t.Id)
                .SequenceEqual(new[]{"all","end","rings","magic","pyro","faith","gesture"}),"Steam achievement map across both groups");
            var schema=SteamFixture(true);
            var sample=SteamFixture(false);
            foreach(var invalid in new[]{SteamFixture(false,1),sample.Take(sample.Length-1).ToArray(),
                sample.Concat(new byte[]{8}).ToArray(),new byte[]{0,2,3},new byte[]{11,0,8}})
            {
                bool rejected=false;
                try { SteamProgress.Decode(schema,invalid); }
                catch(InvalidDataException) { rejected=true; }
                Check(rejected,"reject incomplete or pending Steam data");
            }
            var c=new Character{Journey=3,HistoryReadable=true,Steam=cache};
            var j=new Journal();
            var h=new HeroPlan{Lap=3,Ending="usurp"};
            Planner Build()=>new Planner(book,j,h,c,book.Catalog.Compare(c));
            foreach(var i in book.Catalog.Items.Where(i=>i.Achievement && i.Name!="郑重道谢")) c.Add(i.Id,"背包");
            var p=Build();
            Check(p.Steps.All(s=>s.Lap==3 && s.Group!="强化") && p.Steps.Single(s=>s.Group=="结局").Key=="end"
                && p.Remaining==1 && j.Unlocked.Count==0,"only third lap and fire keeper ending, no Steam state persisted");
            c.Steam=null;h.Ending="";
            j.Unlocked=book.Trophies.Select(t=>t.Id).Except(new[]{"firemax","estus","all"}).ToList();
            var bits=new byte[91*1280];
            foreach(var hit in JourneyFacts.Upgrades.Where(s=>s.key!="e03" && s.key!="b07"))
            {
                var flag=Reward.Flag(hit.block,hit.flag,0,"");
                bits[flag.Offset]|=(byte)(1<<flag.Bit);
            }
            c.Facts.ReadEvents(bits,0);
            Check(c.Facts.Picked.Count==19 && Build().Steps.Where(s=>s.Group=="强化").Select(s=>s.Key)
                .SequenceEqual(new[]{"e03","b07"}),"only uncollected shard and bone locations");
            c.HistoryReadable=false;
            Check(Build().Steps.Count(s=>s.Group=="强化" && s.Review)==21,"unverified pickup flags are ignored");
            c.HistoryReadable=true;
            Reader.Note(c,0x40000096+18,"背包",12);
            Reader.Note(c,0x400000be+18,"背包",2);
            c.Facts.Goods[0x4000085d]=1;
            c.Facts.Goods[0x4000085f]=1;
            Check(Build().Steps.Where(s=>s.Group=="强化").Select(s=>s.Key).OrderBy(k=>k)
                .SequenceEqual(new[]{"burnBone","turnFlask"}),"use held materials before hunting more");
            c.Facts.Goods[0x400000be]=3;
            c.Facts.EstusLevel=10;
            Check(Build().Steps.Count==0 && j.Unlocked.Count==40,"full upgrades without a Steam cache");
        }
    }
}
