using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    // Ordered by the guide, not by the time a fire was lit. Branches can be visited out of order.
    internal sealed class JourneyStage
    {
        internal sealed class Point
        {
            public readonly string Name,Key;
            public Point(string name,string key) { Name=name;Key=key; }
        }
        static Point At(string name,string key="")=>new Point(name,key);
        static readonly Dictionary<string,Point[][]> Routes=new Dictionary<string,Point[][]>{
            ["游戏本体"]=new[]{
                new[]{At("传火祭祀场","home"),At("灰烬墓地","ash"),At("灰烬审判者古达","gundyr"),At("无主墓地","graves"),At("英雄古达","champion")},
                new[]{At("洛斯里克高墙"),At("高墙边塔","wall"),At("冷冽谷的玻尔多","vordt"),At("冷冽谷的舞娘","dancer"),At("妖王欧斯罗艾斯","oceiros")},
                new[]{At("高墙下方"),At("不死聚落","settle"),At("悬崖下地下室"),At("颓旧桥端"),At("游魂穴居地")},
                new[]{At("活祭品之路"),At("路半边寨","road"),At("磔罚森林","woods"),At("结晶老者","sage"),At("法兰要塞"),At("要塞遗迹","keep"),At("要塞外围"),At("法兰老狼"),At("深渊监视者","watchers")},
                new[]{At("幽邃教堂"),At("净身小教会","chapel"),At("罗莎莉亚的寝室","rosaria"),At("幽邃主教群","deacons")},
                new[]{At("卡萨斯地下墓地","cat"),At("废弃地下墓地","lake"),At("老王前厅"),At("恶魔遗迹","ruins"),At("老恶魔王","oldking"),At("霸王沃尼尔","wolnir")},
                new[]{At("冷冽谷伊鲁席尔"),At("伊鲁席尔街道","cold"),At("幽儿希卡教会","church"),At("离街废屋","manor"),At("教宗沙力万","pontiff"),At("储水槽","reserve"),At("亚诺尔隆德","londo"),At("俘虏之塔"),At("吞噬神明的艾尔德利奇","aldrich")},
                new[]{At("伊鲁席尔地下监牢","dungeon"),At("罪业之都","capital"),At("巨人尤姆","yhorm")},
                new[]{At("洛斯里克城","castle"),At("龙训练场","barracks"),At("猎龙铠甲","armour"),At("大书库","archive"),At("孪生王子","twins")},
                new[]{At("古龙顶端","peak"),At("龙人灵庙","wyvern"),At("大钟楼","bell"),At("无名王者","nameless")},
                new[]{At("无火的祭祀场"),At("初始之火的火炉","kiln")}
            },
            ["绘画世界"]=new[]{
                new[]{At("雪原","snow"),At("吊桥近窟")},
                new[]{At("鸦村"),At("雪山山道")},
                new[]{At("绘画底层"),At("王者的守墓人","grave")},
                new[]{At("艾雷德尔礼拜堂"),At("芙莉德修女","friede")}
            },
            ["环印城"]=new[]{
                new[]{At("聚集地","heap")},
                new[]{At("推土塔残骸"),At("推土塔残骸内部","earthen"),At("恶魔王子","demon")},
                new[]{At("王庙瞭望台"),At("环状墙内侧","ring")},
                new[]{At("环印城市街","swamp")},
                new[]{At("公墓","shared"),At("吞噬黑暗的米狄尔","midir"),At("费莲诺尔教堂","spear")},
                new[]{At("费莲诺尔寝房","awaken"),At("奴隶骑士盖尔","gael")}
            }
        };
        public static IEnumerable<Point> MainPoints=>Routes["游戏本体"].SelectMany(group=>group);
        public static string Region(string fire)
        {
            if(fire=="熏烟湖") return "卡萨斯地下墓地";
            if(fire=="艾雷德尔礼拜所") return "艾雷德尔绘画世界";
            foreach(var pair in Routes)
                for(int i=0;i<pair.Value.Length;i++)
                    if(pair.Value[i].Any(p=>p.Name==fire))
                        return pair.Key=="绘画世界"?"艾雷德尔绘画世界":
                            pair.Key=="环印城"?(i<2?"聚集地":"环印城"):QuestCalendar.Stages[pair.Key][i];
            return fire;
        }
        readonly HashSet<string> marks,lit;
        public JourneyStage(HashSet<string> confirmed,IEnumerable<string> fires)
        {
            marks=new HashSet<string>(confirmed);
            lit=new HashSet<string>(fires);
            marks.UnionWith(lit);
        }
        public Point[] Points(string edition,int column)=>Routes[edition][column];
        public bool Lit(Point point)=>lit.Contains(point.Name);
        public string Known(Point point)=>marks.Contains(point.Name) || point.Key!="" && marks.Contains(point.Key)?point.Name:null;
        // The travel menu groups some late destinations with early regions.
        // Compare progression separately, so visiting the Archives still outranks the optional Peak.
        static readonly string[] MainRoad={
            "灰烬墓地","灰烬审判者古达","传火祭祀场","洛斯里克高墙","高墙边塔","冷冽谷的玻尔多","高墙下方","不死聚落",
            "悬崖下地下室","颓旧桥端","游魂穴居地","活祭品之路","路半边寨","磔罚森林","结晶老者","法兰要塞",
            "要塞遗迹","要塞外围","法兰老狼","幽邃教堂","净身小教会","罗莎莉亚的寝室","幽邃主教群","深渊监视者",
            "卡萨斯地下墓地","废弃地下墓地","老王前厅","恶魔遗迹","老恶魔王","霸王沃尼尔","冷冽谷伊鲁席尔","伊鲁席尔街道",
            "幽儿希卡教会","离街废屋","教宗沙力万","储水槽","亚诺尔隆德","俘虏之塔","吞噬神明的艾尔德利奇","伊鲁席尔地下监牢",
            "罪业之都","巨人尤姆","冷冽谷的舞娘","妖王欧斯罗艾斯","无主墓地","英雄古达","洛斯里克城","龙训练场",
            "猎龙铠甲","古龙顶端","龙人灵庙","大钟楼","无名王者","大书库","孪生王子","无火的祭祀场",
            "初始之火的火炉"};
        public int Column(string edition)
        {
            string last=Latest(edition);
            return System.Array.FindIndex(Routes[edition],group=>group.Any(p=>p.Name==last));
        }
        public string Latest(string edition)
        {
            var known=Routes[edition].SelectMany(g=>g).Where(p=>Known(p)!=null).Select(p=>p.Name);
            if(edition=="游戏本体") return MainRoad.LastOrDefault(new HashSet<string>(known).Contains)??"";
            // The chapel can be reached from the bridge long before the final fight.
            if(edition=="绘画世界" && !known.Contains("芙莉德修女"))
                return known.LastOrDefault(s=>s!="艾雷德尔礼拜堂")??known.LastOrDefault()??"";
            return known.LastOrDefault()??"";
        }
    }
}
