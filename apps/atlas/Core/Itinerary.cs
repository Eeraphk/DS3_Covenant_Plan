using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Collections.Generic;

namespace EmberAtlas
{
    internal sealed class Road
    {
        public string Id, Until, Fire, Zone, Title, Body, Warning;
        // The old Horace checkpoint does not record what the player told Anri.
        public string AlternateFire=>Id=="anriHollow"?"幽邃教堂":"";
        public string FireHint=>AlternateFire==""?Fire:"熏烟湖或教堂";
        public QuestLife Life;
        public string[] Needs;
        public int Rank;
        public bool Travel => Itinerary.Stops.ContainsKey(Id);
        public bool Upgrade => Id=="turnFlask" || Id=="burnBone" || Id=="forge" || Id.StartsWith("coal") || Id.StartsWith("inf") ||
            (Id.Length==3 && Char.IsDigit(Id[1]));
    }

    internal sealed class Pickup
    {
        public Item Item;
        public string[] Gates;
        public int Soul;
    }

    internal sealed class Trophy
    {
        public string Id {get;set;}
        public string Title {get;set;}
        public string Group {get;set;}
        public string Detail {get;set;}
        public string Rule {get;set;}
        public int[] Items;
    }

    internal sealed class Itinerary
    {
        public readonly Dictionary<string,Road> Roads=new Dictionary<string,Road>();
        public readonly Dictionary<int,Pickup> Drops=new Dictionary<int,Pickup>();
        public readonly List<Trophy> Trophies=new List<Trophy>();
        public readonly List<Quest> Quests=new List<Quest>();
        public readonly NestTrade[] Nest;
        public readonly Dictionary<int,NestTrade> NestRewards;
        readonly Item[] guideItems;
        public readonly QuestCalendar Calendar;
        public readonly Catalog Catalog;
        public static readonly string[] Finals={"usurp","end","link"};
        public static readonly Dictionary<string,string> Stops=new Dictionary<string,string>{
            {"ash","灰烬墓地"},{"home","传火祭祀场"},{"wall","高墙边塔"},{"settle","不死聚落"},{"road","路半边寨"},
            {"woods","磔罚森林"},{"keep","要塞遗迹"},{"chapel","净身小教会"},
            {"rosaria","罗莎莉亚的寝室"},{"cat","卡萨斯地下墓地"},{"lake","废弃地下墓地"},{"ruins","恶魔遗迹"},
            {"cold","伊鲁席尔街道"},{"church","幽儿希卡教会"},{"manor","离街废屋"},{"reserve","储水槽"},
            {"londo","亚诺尔隆德"},{"dungeon","伊鲁席尔地下监牢"},{"capital","罪业之都"},
            {"graves","无主墓地"},{"peak","古龙顶端"},{"bell","大钟楼"},{"castle","洛斯里克城"},
            {"barracks","龙训练场"},{"archive","大书库"},{"kiln","初始之火的火炉"},{"snow","雪原"},
            {"heap","聚集地"},{"earthen","推土塔残骸内部"},{"ring","环状墙内侧"},{"swamp","环印城市街"},
            {"shared","公墓"},{"awaken","费莲诺尔寝房"}
        };

        static readonly string[][] Areas={
            new[]{"传火祭祀场","祭祀场房梁"},new[]{"洛斯里克高墙","高墙边塔","冷冽谷的玻尔多","冷冽谷的舞娘"},
            new[]{"不死聚落","高墙下方","悬崖下地下室","颓旧桥端","游魂穴居地"},
            new[]{"活祭品之路","路半边寨","磔罚森林"},new[]{"法兰要塞","要塞遗迹","要塞外围","法兰老狼","深渊监视者"},
            new[]{"幽邃教堂","净身小教会","罗莎莉亚的寝室","幽邃主教群"},new[]{"熏烟湖","老恶魔王","废弃地下墓地","恶魔遗迹","老王前厅"},
            new[]{"冷冽谷伊鲁席尔","伊鲁席尔街道","幽儿希卡教会","离街废屋","储水槽","教宗沙力万"},new[]{"亚诺尔隆德","俘虏之塔","吞噬神明的艾尔德利奇"},
            new[]{"无主墓地","英雄古达"},new[]{"古龙顶端","大钟楼"},new[]{"洛斯里克城","龙训练场","猎龙铠甲"},new[]{"大书库","孪生王子"},
            new[]{"艾雷德尔绘画世界","雪原","吊桥近窟","芙莉德修女","艾雷德尔礼拜所","绘画底端","鸦村","雪山山道"},
            new[]{"聚集地","推土塔残骸","推土塔残骸内部"},new[]{"环印城","环状墙内侧","环印城市街","公墓","吞噬黑暗的米狄尔","费莲诺尔教堂","费莲诺尔寝房"}
        };
        internal static string Area(string fire)=>Areas.FirstOrDefault(a=>a.Contains(fire))?[0]??fire;
        static int Hex(string s)=>Int32.Parse(s,NumberStyles.HexNumber,CultureInfo.InvariantCulture);
        static string Str(string raw)=>raw=="-"?"":raw;
        static string[] Split(string raw)=>Str(raw).Split(new[]{','},StringSplitOptions.RemoveEmptyEntries);

        public Itinerary(Catalog catalog)
        {
            Catalog=catalog;
            foreach(var row in Tables.Read("journey",7))
            {
                var node=new Road{Id=row[0],Rank=(Roads.Count+1)*10,Needs=Split(row[1]),Until=Str(row[2]),
                    Fire=row[3],Zone=Area(row[3]),Title=row[4],Body=row[5],Warning=Str(row[6])};
                if(node.Needs.Any(x=>!Roads.ContainsKey(x))) throw new InvalidDataException("路线前置顺序异常 "+node.Id);
                Roads.Add(node.Id,node);
            }
            foreach(var action in new[]{"turnFlask","burnBone"})
            {
                bool bone=action=="burnBone";
                Roads.Add(action,new Road{Id=action,Title=bone?"燃烧不死人遗骨":"交付原素碎片",
                    Fire="传火祭祀场",Zone="传火祭祀场",Needs=new[]{"home"},Rank=Roads["home"].Rank+1,Until="",Warning="",
                    Body=bone?"在祭祀场营火燃烧遗骨，恢复量最高 +10。":"向安德烈交付碎片，红蓝瓶合计最多 15 次。"});
            }
            foreach(var node in Roads.Values)
                if(node.Until!="" && (!Roads.ContainsKey(node.Until)||Roads[node.Until].Rank<=node.Rank))
                    throw new InvalidDataException("路线截止点异常 "+node.Id);
            foreach(var row in Tables.Read("routes",3))
            {
                var drop=new Pickup{Item=catalog.ById[Hex(row[0])],Gates=Split(row[1]),Soul=row[2]=="-"?0:Hex(row[2])};
                if(drop.Gates.Length==0 || drop.Gates.Any(x=>!Roads.ContainsKey(x)) ||
                    (drop.Soul!=0 && catalog.ById[drop.Soul].Group!="特殊灵魂"))
                    throw new InvalidDataException("道具路线异常 "+drop.Item.Name);
                Drops.Add(drop.Item.Id,drop);
            }
            foreach(var row in Tables.Read("quests",6))
            {
                var quest=new Quest(row,Quests.Count+1,Drops.Values);
                if(quest.Nodes.Any(id=>!Roads.ContainsKey(id)) || Quests.Any(q=>q.Title==quest.Title))
                    throw new InvalidDataException("支线资料有误 "+quest.Title);
                Quests.Add(quest);
            }
            Nest=Tables.Read("nest",7).Select(row=>new NestTrade(this,row)).ToArray();
            NestRewards=Nest.Where(t=>t.Collectible).ToDictionary(t=>t.Reward.Id);
            if(!Quests.Single(q=>q.Id=="Q22").Rewards.SetEquals(NestRewards.Keys.Concat(new[]{NestTrade.Call})) ||
                Nest.Any(t=>t.Reward.Id==NestTrade.Call))
                throw new InvalidDataException("鸟巢交换清单与支线奖励不符。");
            // Literal material names only. Common verbs such as the miracle
            // "返回" and place names such as "解咒石碑" are not item links.
            var groups=new HashSet<string>{"商店骨灰","人物骨灰","支线信物","结局道具","流程道具","特殊灵魂",
                "誓约材料","钥匙","魔法卷轴","咒术书","奇迹圣典","铁匠余烬"};
            var ids=new HashSet<int>(NestRewards.Values.SelectMany(t=>t.Inputs).Select(i=>i.Id));
            ids.UnionWith(new[]{0x005f8520,0x005fd340,NestTrade.Bracelets});
            guideItems=catalog.ById.Values.GroupBy(i=>i.Name).Where(g=>g.Count()==1).Select(g=>g.Single())
                .Where(i=>ids.Contains(i.Id) || i.Kind==EmberAtlas.Catalog.Extra && groups.Contains(i.Group))
                .OrderByDescending(i=>i.Name.Length).ToArray();
            QuestLife.Load(this);
            Calendar=new QuestCalendar(this);
            foreach(var row in Tables.Read("achievements",5))
            {
                var t=new Trophy{Id=row[0],Title=row[1],Group=row[2],Detail=row[3],Rule=Str(row[4])};
                t.Items=t.Group=="收集"?catalog.Items.Where(i=>i.Kind==t.Rule&&i.Achievement).Select(i=>i.Id).ToArray():
                    t.Group=="誓约"?new[]{Hex(t.Rule)}:new int[0];
                if(t.Items.Any(id=>!Drops.ContainsKey(id)) || (t.Items.Length==0 && t.Id!="all" &&
                   t.Group!="强化" && !Roads.ContainsKey(t.Rule))) throw new InvalidDataException("成就路线异常 "+t.Id);
                Trophies.Add(t);
            }
            if(Quests.Count!=34 || Trophies.Select(x=>x.Id).Distinct().Count()!=43 || Trophies.SelectMany(t=>t.Items).Distinct().Count()!=244 ||
                catalog.Items.Any(x=>!Drops.ContainsKey(x.Id))) throw new InvalidDataException("规划资料不完整。");
        }
        public IEnumerable<(int start,Item target)> GuideLinks(Item article,string text)
        {
            // At the same offset prefer the whole name, e.g. 离群恶魔的灵魂
            // over a shorter match later in the phrase.
            for(int cursor=0;cursor<text.Length;)
            {
                int next=text.Length;
                Item target=null;
                foreach(var item in guideItems)
                {
                    int index=text.IndexOf(item.Name,cursor,StringComparison.Ordinal);
                    if(index>=0 && index<next) { next=index;target=item; }
                }
                if(target==null) yield break;
                if(target!=article) yield return (next,target);
                cursor=next+target.Name.Length;
            }
        }
    }

    internal sealed class Step
    {
        public string Key {get;set;}
        public string Title {get;set;}
        public string Where {get;set;}
        public string Zone {get;set;}
        public string Deadline=>Timing.Event;
        public string StageFire="";
        public QuestLimit Timing=new QuestLimit();
        public QuestLimit RouteLimit;
        public QuestLimit DisplayLimit=>RouteLimit??Timing;
        public string AlternateFire="";
        public string Location=>StageFire==""?Where:QuestTiming.Location(StageFire,Where,AlternateFire);
        public bool InArea(string area)=>Zone==area || (StageFire!="" && Itinerary.Area(StageFire)==area) ||
            (AlternateFire!="" && Itinerary.Area(AlternateFire)==area);
        public string[] Predecessors=new string[0],RewardGates=new string[0];
        // The chosen fight is part of this journey's route, not a fixed game requirement.
        public string OutingBoss="",NewVictory="";
        public string Action {get;set;}
        public string Warning {get;set;}="";
        public string Reason {get;set;}="";
        public string Group {get;set;}
        public int Lap {get;set;}
        public int Order {get;set;}
        public Item Item {get;set;}
        public bool Optional, Transit, Main, Review, Done, Manual, Deferred, Inferred;
        public string Blocker="";
        public string Subtitle=>Where+"   ·   "+Group;
        public string Tag=>Done&&Review?"待核对":Inferred?"推断":Done?"已完成":Deferred?"已延后":Review?"待核对":DisplayLimit.Kind==LimitKind.Hard?"易错过":DisplayLimit.Kind==LimitKind.Suggested?"建议":DisplayLimit.Kind==LimitKind.Branch?"分支":Reason!=""?"有条件":"";
        public string Search=>Item==null?EmberAtlas.Item.Normalize(Title+Zone+Location+StageFire+Group+Action+(Title.Contains("原素碎片")?"元素碎片":"")):
            Item.Terms+EmberAtlas.Item.Normalize(Title+Where+Group);
        public string Identifier=>Key+"@"+Lap;
        public static string For(int id)=>"i"+id.ToString("x8");
    }
}
