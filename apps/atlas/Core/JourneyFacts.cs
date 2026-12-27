using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Reflection;
using System.Collections.Generic;

namespace EmberAtlas
{
    internal static class Tables
    {
        public static IEnumerable<string[]> Read(string name,int fields)
        {
            using(var input=Assembly.GetExecutingAssembly().GetManifestResourceStream("EmberAtlas.Catalog."+name+".v1.tsv"))
            using(var reader=new StreamReader(input,new UTF8Encoding(false,true)))
            {
                string line;
                while((line=reader.ReadLine())!=null)
                {
                    if(line.Length==0 || line[0]=='#') continue;
                    string[] row=line.Split('\t');
                    if(row.Length!=fields) throw new InvalidDataException("规划资料字段异常 "+name+" "+row[0]);
                    yield return row;
                }
            }
        }
    }

    // Current-lap map events and loot are independent from cross-lap victories.
    // Never use a previous victory, an equipped item or an unlit fire to close a quest.
    internal sealed class JourneyFacts
    {
        public readonly Dictionary<int,int> Goods=new Dictionary<int,int>();
        public readonly HashSet<string> Infusions=new HashSet<string>();
        public readonly HashSet<string> Fires=new HashSet<string>();
        public readonly HashSet<string> Dead=new HashSet<string>();
        public readonly HashSet<string> Uncertain=new HashSet<string>();
        public readonly HashSet<string> Victories=new HashSet<string>();
        public readonly HashSet<string> Endings=new HashSet<string>();
        public bool MaxWeapon;
        public int EstusLevel=-1;
        // Charges can be spent. A lower count is not proof of the capacity.
        public int Charges => Quantity(0x40000096)+Quantity(0x400000be);
        public bool FullFlasks => Charges==15;
        public readonly HashSet<string> StoryEvents=new HashSet<string>();
        public readonly HashSet<string> Picked=new HashSet<string>();
        // PC per-cycle lots. b05 is the worm's guaranteed Lightning Stake + bone drop.
        internal static readonly (string key,int block,int flag)[] Upgrades={
            ("e01",84,1060),
            ("e02",69,1530),
            ("e03",71,1330),
            ("e04",75,870),
            ("e05",78,1080),
            ("e06",75,1410),
            ("e07",82,1470),
            ("e08",81,930),
            ("e09",83,1875),
            ("e10",69,904),
            ("e11",77,1004),
            ("b01",71,914),
            ("b02",78,944),
            ("b03",75,1150),
            ("b04",82,1780),
            ("b05",82,1821),
            ("b06",82,1330),
            ("b07",81,1120),
            ("b08",83,1780),
            ("b09",70,1004),
            ("b10",77,1500),
        };
        public int Quantity(int id) => Goods.TryGetValue(id,out int n)?n:0;
        public int Sigils => Quantity(0x400001ea);

        static readonly Reward[] FiresTable=Tables.Read("fires",3)
            .Select(f=>Reward.Flag(int.Parse(f[0]),int.Parse(f[1]),0,f[2])).ToArray();

        // Map block, local event, boss lot (50002xxx), historical 63xx.
        static readonly (string key,int block,int map,int lot,int victory)[] Bosses={
            ("gundyr",18,800,2180,6319),("vordt",3,800,2000,6301),("tree",5,800,2060,6303),
            ("sage",9,850,2090,6306),("deacons",12,800,2111,6311),("watchers",9,800,2100,6307),
            ("wolnir",16,800,2140,6315),("oldking",16,830,2150,6317),
            ("pontiff",15,800,2120,6314),("aldrich",15,850,2130,6313),("yhorm",17,800,2170,6318),
            ("dancer",3,890,2010,6300),("oceiros",3,830,2020,6302),("champion",18,830,2190,6320),
            ("wyvern",7,800,2070,6305),("nameless",7,850,2080,6304),("armour",4,800,2030,6308),
            ("twins",11,830,2040,6309),("cinder",19,800,2200,6321),
            ("friede",20,800,2300,6322),("grave",20,860,2320,6323),("demon",23,800,2330,6324),
            ("spear",24,800,2341,6325),("midir",24,850,2350,6326),("gael",25,800,2360,6327)
        };
        static readonly (string key,int offset,int bit)[] StoryLots={
            ("ledo",86762,7),("moaning",86760,3),("dunnel",86751,7),
            ("kirk",86750,1),("alva",86743,3),("creighton",86744,5),
            ("tsorigBody",86745,2),("hawk",86649,7),("torso",86650,0),
            ("grass",86654,3),("morion",86645,7),("hawkRing",86667,4)
        };
        public void ReadEvents(byte[] data,int flags)
        {
            bool Set(int block,int code)=>Reward.Flag(block,code,0,"").IsSet(data,flags);
            // Specific one-journey reward events only. Offsets in the community
            // table include the 111-byte prefix before our flag array. Neither
            // owning these items nor a shared loot flag proves a particular route.
            foreach(var ev in StoryLots)
                if(new Reward(ev.offset-111,ev.bit,0).IsSet(data,flags)) StoryEvents.Add(ev.key);
            foreach(var spot in Upgrades)
                if(Set(spot.block,spot.flag)) Picked.Add(spot.key);
            foreach(var fire in FiresTable)
                if(fire.IsSet(data,flags)) Fires.Add(fire.Source);
            foreach(var boss in Bosses)
            {
                if(Set(0,boss.victory)) Victories.Add(boss.key);
                bool map=Set(boss.block,boss.map), lot=Set(67,boss.lot);
                // Community tables disagree on 13700800 vs 13700850. A unique
                // boss bonfire plus that boss's lot disambiguates a split pair.
                if(boss.block==15 && Set(15,800)!=Set(15,850))
                {
                    string fire=boss.key=="pontiff"?"教宗沙力万":"吞噬神明的艾尔德利奇";
                    if(lot && Fires.Contains(fire)) Dead.Add(boss.key);
                    else if(lot || Fires.Contains(fire)) Uncertain.Add(boss.key);
                    continue;
                }
                if(map!=lot) Uncertain.Add(boss.key);
                else if(map) Dead.Add(boss.key);
            }
            // Ending bits are hints only, never platform achievements or evidence
            // that this particular journey has ended. Bit 6 is not independently proven.
            if(Set(0,9920)) Endings.Add("link");
            if(Set(0,9922)) Endings.Add("end");
        }
    }
}
