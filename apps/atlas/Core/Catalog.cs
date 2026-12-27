using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;

namespace EmberAtlas
{
    internal enum State { Unknown, Held, Former, Missing, Review }

    internal sealed partial class Item
    {
        public int Id { get; private set; }
        public int IconId { get; internal set; }
        public string Kind { get; private set; }
        public string Group { get; private set; }
        public string Set { get; private set; }
        public string Name { get; private set; }
        public string DisplayName { get; private set; }
        public string English { get; private set; }
        public string Alias { get; private set; }
        public int Dlc { get; private set; }
        public bool Achievement { get; private set; }
        public int Cycle { get; private set; }
        public string Zone { get; private set; }
        public string Fire { get; private set; }
        public string Guide { get; private set; }
        public string Caution { get; private set; }
        public string Reference { get; private set; }
        public string Terms { get; private set; }
        readonly string primary, english, aliases;
        public string Edition => Dlc==1 ? "艾雷德尔绘画世界" : Dlc==2 ? "环印城 DLC" : "本体";
        public string TypeLabel => Kind==Catalog.Extra ? Group : String.IsNullOrEmpty(Group) || Kind=="戒指" ? Kind : Kind+" · "+Group;
        public string Journey => Cycle==1 ? "一周目起" : Cycle==2 ? "二周目起" : "三周目起";
        public string Short => (Dlc==0 ? "" : "DLC "+Dlc+"  ·  ")+ (Cycle>1 ? Journey+"  ·  " : "")+(Kind==Catalog.Extra?Group:Kind);
        public string Subtitle => Short+"   ·   "+Zone;

        internal Item(string[] f)
        {
            if (f.Length!=15) throw new InvalidDataException("清单字段缺失。");
            Id=int.Parse(f[0],NumberStyles.HexNumber,CultureInfo.InvariantCulture);
            Kind=f[1]; Group=f[2]; Set=f[3]; DisplayName=Name=f[4]; English=f[5]; Alias=f[6]; Dlc=int.Parse(f[7]);
            Achievement=f[8]=="1"; Cycle=int.Parse(f[9]); Zone=f[10]; Fire=f[11];
            Guide=f[12]; Caution=f[13]; Reference=f[14];
            if (Name.Length==0 || English.Length==0 || Zone.Length==0 || Fire.Length==0 || Guide.Length==0 ||
                Cycle<1 || Cycle>3 || Dlc<0 || Dlc>2 || (Achievement && Dlc!=0))
                throw new InvalidDataException("清单条目有误。");
            Terms=Normalize(String.Join(" ",Name,English,Alias,Kind,Set,Group,Zone,Fire,Guide));
            primary=Normalize(Name); english=Normalize(English); aliases=Normalize(Alias);
        }

        public int Rank(string term)
        {
            if (term==primary || term==english) return 0;
            if (term==aliases) return 1;
            if (primary.StartsWith(term,StringComparison.Ordinal) || english.StartsWith(term,StringComparison.Ordinal)) return 2;
            if (primary.Contains(term) || english.Contains(term) || aliases.Contains(term)) return 3;
            return 4;
        }

        internal void DistinguishSet()
        {
            DisplayName=Name+"（"+Set+"套装）";
            Terms+=Normalize(DisplayName);
        }

        internal static string Normalize(string s)
        {
            return new string(s.Replace('＋','+').ToLowerInvariant()
                .Where(c=>char.IsLetterOrDigit(c)||c=='+').ToArray());
        }
    }

    internal sealed partial class Entry
    {
        public Item Item { get; private set; }
        public State Status { get; private set; }
        public string Evidence { get; private set; }
        public string StatusText => Labels[(int)Status];
        public string StatusLabel => (Status==State.Held?"✓  ":Status==State.Review?"?  ":"")+StatusText;
        public string Speech => Item.DisplayName+" · "+StatusText+(Item.Achievement?" · 成就所需":"");
        private static readonly string[] Labels={"未检测","已持有","曾获得","缺失","待核对"};
        public string Tone => Tones[(int)Status];
        private static readonly string[] Tones={"#B9B0A3","#8BD6B2","#ABBDDC","#FFAA73","#D4B3FF"};

        internal Entry(Item item,Character player,bool uncertain)
        {
            Item=item;
            HashSet<string> found;
            if (player==null) { Status=State.Unknown; Evidence=""; }
            else if (player.Owned.TryGetValue(item.Id,out found))
            {
                Status=State.Held;
                Evidence=String.Join("   /   ",found.OrderBy(s=>s));
            }
            else if (uncertain)
            {
                Status=State.Review; Evidence="记录不完整";
            }
            else if (player.Past.ContainsKey(item.Id) && player.Journey>=item.Cycle)
            {
                Status=State.Former;
                Evidence=player.Past[item.Id]+"记录";
            }
            else
            {
                Status=State.Missing;
                Evidence="";
                if (item.Id==0x60000010 && player.HistoryReadable && player.WatchersDefeated.HasValue)
                    Evidence=player.WatchersDefeated.Value
                        ? "已击败深渊监视者，请等下周目再召唤海泽尔。"
                        : "本周目未见击败记录。先召唤海泽尔，再打深渊监视者。";
            }
        }
    }

    internal sealed class Catalog
    {
        public const string Extra="物资附录";
        public readonly List<Item> Items = new List<Item>();
        public readonly List<Item> Supplies = new List<Item>();
        internal readonly Dictionary<int,Item> ById = new Dictionary<int,Item>();
        public static readonly string[] Kinds={"武器","防具","戒指","魔法","咒术","奇迹","肢体动作","誓约","特殊道具"};
        public Catalog()
        {
            Load("collection",Items);
            Load("supplies",Supplies);
            foreach(var same in Items.GroupBy(i=>i.Name).Where(g=>g.Count()>1))
                foreach(var item in same) item.DistinguishSet();
            var rings=Items.Where(i=>i.Kind=="戒指" && !i.Name.Contains("+")).ToDictionary(i=>i.Name);
            foreach(var item in ById.Values)
                item.IconId=item.Kind=="戒指" && item.Name.Contains("+") ?
                    rings[item.Name.Split('+')[0]].Id : item.Id;
            if (Items.Count!=934 || Items.Count(x=>x.Achievement)!=244 ||
                Supplies.Count!=212 || Supplies.Any(i=>i.Achievement || i.Kind!=Extra) ||
                Kinds.Any(k=>!Items.Any(x=>x.Kind==k))) throw new InvalidDataException("内置图鉴不完整。");
        }
        void Load(string table,List<Item> target)
        {
            using (var input=Assembly.GetExecutingAssembly().GetManifestResourceStream("EmberAtlas.Catalog."+table+".v1.tsv"))
            using (var reader=new StreamReader(input,new UTF8Encoding(false,true)))
            {
                string line;
                while((line=reader.ReadLine())!=null)
                {
                    var item=new Item(line.Split('\t'));
                    target.Add(item);
                    ById.Add(item.Id,item);
                }
            }
        }
        public List<Entry> Compare(Character player,bool extras=false)
        {
            // Unlisted IDs are independent inventory records. Only a damaged table
            // (e.g. gestures) makes its whole category uncertain.
            return (extras?Supplies:Items).Select(i=>new Entry(i,player,player!=null &&
                (player.Uncertain.Contains(i.Kind) || player.UnclearItems.Contains(i.Id) ||
                 player.KeysUncertain && (i.Kind==Extra || i.Kind=="特殊道具")))).ToList();
        }
    }

    internal sealed class Filter
    {
        public string Query="", Kind="", Zone="", Group="";
        public int Edition=-1, Cycle=0;
        public bool Achievement;
        public IEnumerable<Entry> Apply(IEnumerable<Entry> rows)
        {
            var terms=Query.Split((char[])null,StringSplitOptions.RemoveEmptyEntries).Select(Item.Normalize)
                .Where(t=>t.Length>0).ToArray();
            var result=rows.Where(x=>
                (!Achievement || x.Item.Achievement) &&
                (Edition<0 || x.Item.Dlc==Edition) && (Cycle==0 || x.Item.Cycle==Cycle) &&
                (Kind=="" || x.Item.Kind==Kind) && (Zone=="" || x.Item.Zone==Zone) &&
                (Group=="" || x.Item.Group==Group) && terms.All(t=>x.Item.Terms.Contains(t)));
            string term=String.Concat(terms);
            return term==""?result:result.OrderBy(x=>x.Item.Rank(term));
        }
    }
}
