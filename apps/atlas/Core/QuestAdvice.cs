using System;
using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal enum LimitKind { None, Suggested, Hard, Branch }
    internal sealed class QuestLimit
    {
        public readonly string Event, Fire, Name;
        public readonly LimitKind Kind;
        public QuestLimit(string key="",string fire="",string name="",LimitKind kind=LimitKind.None)
        { Event=key;Fire=fire;Name=name;Kind=kind; }
        public string Label=>Kind==LimitKind.None?"未确认固定截止":
            (Kind==LimitKind.Suggested?"建议 · ":Kind==LimitKind.Branch?"路线选择 · ":"最晚 · ")+Name+"前";
    }

    internal sealed partial class Planner
    {
        // Use a reachable landmark, never the bonfire unlocked by the fight itself.
        static readonly Dictionary<string,(string fire,string name)> Limits=new Dictionary<string,(string,string)>{
            {"watchers",("要塞外围","击败深渊监视者")},{"tree",("颓旧桥端","咒蚀大树砸塌地板")},
            {"pontiff",("幽儿希卡教会","击败教宗沙力万")},{"aldrich",("亚诺尔隆德","击败吞噬神明的艾尔德利奇")},
            {"deacons",("净身小教会","击败幽邃主教群")},{"wolnir",("卡萨斯地下墓地","击败霸王沃尼尔")},
            {"oldking",("恶魔遗迹","击败老恶魔王")},{"dungeon",("离街废屋","进入伊鲁席尔地下监牢")},
            {"scholar",("大书库","交齐卷轴并买齐魔法")},
            {"yhorm",("罪业之都","击败巨人尤姆")},{"kiln",("传火祭祀场","献齐薪王柴薪并举行仪式")},
            {"cinder",("初始之火的火炉","击败薪王们的化身")},{"friede",("艾雷德尔礼拜堂","击败芙莉德修女")},
            {"spear",("公墓","通过教堂之枪")},{"awaken",("费莲诺尔教堂","唤醒费莲诺尔")}
        };
        // Until is also used for conservative scheduling. Only unambiguous windows
        // get the red hard-stop marker. A passed window never proves a failed task.
        static readonly HashSet<string> HardStops=new HashSet<string>{
            "yoel","yuria","mound","kirk","earlyGotthard","pale","paleInv","heyselInv","heysel","tsorig","cuculus",
            "creighton","pale2","duel","gotthard","alva","cell","shira","shiraEnd","saveAnri","anriSword","ludleth","yuriaSummon"
        };
        // No implicit deadline just because a later entry belongs to the same NPC.
        // Route advice in the catalogue has to name the relevant event explicitly.
        static QuestLimit TimingFor(Road node)
        {
            if(node.Id=="sirris" || node.Id=="bow" || node.Id=="hodrick" || node.Id=="oath")
                return new QuestLimit("tongue","罗莎莉亚的寝室","向罗莎莉亚贡献发青舌头",LimitKind.Branch);
            if(node.Id=="paleShop")
                return new QuestLimit("healSigil","传火祭祀场","与尤莉雅敌对",LimitKind.Branch);
            if(node.Until=="") return new QuestLimit();
            var at=Limits[node.Until];
            return new QuestLimit(node.Until,at.fire,at.name,HardStops.Contains(node.Id)?LimitKind.Hard:LimitKind.Suggested);
        }

        public QuestLimit Limit(QuestState state,Road node)=>Scheduled(node)?.Timing??TimingFor(node);

        // Recommendations that have been overtaken call for a check in game.
        // Never infer a missed reward, a death or a completed dialogue from them.
        bool ThiefGone(Road n)=>ThiefAshes && (n.Id=="thief" || n.Id=="loretta" || n.Id=="raid1" ||
            n.Id=="raidBoss" || n.Id=="firstback" || n.Id=="raid2" || n.Id=="return2" || n.Id=="raid3");
        bool OrbeckAshes=>Current && Carry(0x40000840);
        bool MissingVisitor(Road n)=>ThiefGone(n) ||
            OrbeckAshes && (n.Id=="orbeck" || n.Id=="scroll" || n.Id=="seller" || n.Id=="scholar" || n.Id=="morionPact") ||
            (n.Id=="hawkGift" || n.Id=="hawkTalk") && (Done("grass") || Done("hawk"));
        bool VerifyWindow(Road n)=>MissingVisitor(n) || Current && n.Until!="" && !HardStops.Contains(n.Id) && Closed(n.Until);
        string WindowMessage(Road n)
        {
            if(ThiefGone(n)) return "已持有葛雷瑞特的骨灰。本轮不能再派他外出，交给祭祀场侍女后核对商品。";
            if(n.Id=="hawkGift" || n.Id=="hawkTalk") return "霍克伍德已离开祭祀场。先核对法兰戒指和动作「失意」，盾可去墓碑旁找。";
            if(n.Id=="morionPact" && OrbeckAshes) return "已有欧贝克的骨灰。先找尤莉雅核对委托，想换剑就别交给侍女。";
            if(n.Id=="seller") return OrbeckAshes?"已有欧贝克的骨灰。请核对稚嫩龙徽戒指、沉眠龙徽戒指和动作「密探」。":
                "欧贝克可能已经离开。先查两枚戒指和动作，仍在祭祀场就继续交谈。";
            if(OrbeckAshes && (n.Id=="orbeck" || n.Id=="scroll" || n.Id=="scholar"))
                return "已有欧贝克的骨灰，本轮不能再招募或交卷。先核对已学魔法和赠礼，想换剑就保留骨灰。";
            if(n.Id=="raid2" || n.Id=="return2")
                return "已到监牢。先确认葛雷瑞特和救援者的去向，未确认前不要再派他外出。";
            if(n.Id=="kitchen") return "已到监牢。先确认杰克巴尔多是否已经移到牢房。";
            if(n.Id=="morionPact") return "欧贝克可能已经离开。先核对是否听过尤莉雅的委托，保留骨灰。";
            if(n.Id=="pilgrim" || n.Id=="meet" || n.Id=="anri2" || n.Id=="findAnri" || n.Id=="horace")
                return "已过建议节点。先去教会或暗月灵庙确认安里和巡礼者的去向。";
            return "已过建议节点，请先到现场核对，仍可能补做。";
        }

        const int Tome=0x40000861,FireSoul=0x40000186;
        static readonly int[] LondorMiracles={0x4036a448,0x40378ac0,0x40387520};
        static readonly int[] ShopItems={0x20005050,0x20004fd8,0x00a87500,0x60000011};
        readonly List<string> shopChecks=new List<string>();
        public bool ShopSkipped {get;private set;}
        public bool ShopConfirmed=>hero.Completed.Contains("paleShop") || hero.Completed.Any(k=>k.StartsWith("shop/"));
        bool Carry(int id)=>player!=null && !player.KeysUncertain && !player.UnclearItems.Contains(id) && facts.Quantity(id)>0;
        public string[] ShopConfirmations=>shopChecks.Select(x=>"shop/"+x).ToArray();
        public string ShopNeeds=>string.Join("、",shopChecks);
        void ReviewShop()
        {
            if(player==null || Done("paleShop")) return;
            var goals=new HashSet<int>(Steps.Where(s=>s.Lap==First && s.Item!=null).Select(s=>s.Item.Id));
            void Check(string name)
            {
                if(!hero.Completed.Contains("shop/"+name)) shopChecks.Add(name);
            }
            if(!(nodes.ContainsKey("londorBook") && nodes.ContainsKey("paleShop")) &&
                !Done("londorBook") && !Done("darkTomes") && (LondorMiracles.Any(goals.Contains) ||
                hero.PinnedQuests.Contains("Q11") && HasNode("darkTomes"))) Check("隆道尔点字圣典");
            foreach(int id in ShopItems)
                if(goals.Contains(id) && !Has(id)) Check(items[id].Item.Name);
            if(goals.Contains(0x60000012) && !Has(0x60000012)) Check("战前鞠躬");
            if(shopChecks.Count!=0) return;
            ShopSkipped=!ShopConfirmed;
            passed.Add("paleShop");
            Steps.RemoveAll(s=>s.Lap==First && s.Key=="paleShop");
            foreach(var step in Steps.Where(s=>s.Lap==First && s.Predecessors.Contains("paleShop")))
                step.Predecessors=step.Predecessors.Where(k=>k!="paleShop").ToArray();
            if(!ShopSkipped)
            {
                var record=NodeStep(roads["paleShop"]);
                record.Done=true;record.Manual=true;record.Reason="手动核对";History.Add(record);
            }
        }

        // Trace the actual plan, not the catalogue's list of possible rewards.
        // Ignore ordering constraints added to protect a different quest.
        readonly Dictionary<string,List<Step>> objectives=new Dictionary<string,List<Step>>();
        void IndexObjectives()
        {
            var route=Steps.Where(x=>x.Lap==First).ToDictionary(x=>x.Key);
            foreach(var goal in route.Values.Where(x=>x.Main).OrderBy(x=>x.Optional))
            {
                var seen=new HashSet<string>();
                void Visit(string key)
                {
                    if(!seen.Add(key) || !route.TryGetValue(key,out var step) || step.Optional!=goal.Optional) return;
                    if(!objectives.TryGetValue(key,out var list)) objectives[key]=list=new List<Step>();
                    list.Add(goal);
                    if(step.Transit || bosses.Contains(key) && key!="friede" && key!="grave") return;
                    foreach(var parent in step.Predecessors)
                        if(step.Item!=null || roads[key].Needs.Contains(parent) || key=="anriSet" && parent=="wedding" ||
                           TrialNode(parent) && Trial) Visit(parent);
                }
                foreach(var parent in goal.Predecessors) Visit(parent);
            }
        }
        public Item ObjectiveItem(Road n)=>objectives.TryGetValue(n.Id,out var goals)?
            goals.FirstOrDefault(g=>g.Item!=null)?.Item:null;
        public IEnumerable<string> GoalNames(Road n)=>objectives.TryGetValue(n.Id,out var goals)?
            goals.Select(x=>x.Title):Enumerable.Empty<string>();
        public string Purpose(Road n)
        {
            var names=GoalNames(n).Distinct().ToArray();
            if(names.Length==0 && Scheduled(n)?.Main==true)
                return Itinerary.Finals.Contains(n.Id)?"达成「"+n.Title+"」":"完成「"+n.Title+"」";
            return string.Join("、",names.Take(2))+(names.Length>2?"等 "+names.Length+" 项":"");
        }

        public string ActionText(Road n)=>Scheduled(n)?.Action??SpecificAction(n);
        string SpecificAction(Road n)
        {
            if(player==null) return n.Body;
            if(MissingVisitor(n)) return WindowMessage(n);
            switch(n.Id)
            {
                case "orb":
                    if(Carry(0x400007d1)) return "已有升降机房间的钥匙，从高墙边塔下行开门，乘升降机击败吸魂鬼，再回祭祀场向李奥纳德复命。";
                    return n.Body;
                case "inf3":return Carry(0x4000047e)?"已有火焰宝石，交给安德烈进行火焰质变。":n.Body;
                case "quelanaBook":return Carry(0x40000852)?"将手中的克拉娜的咒术书交给卡露拉。":n.Body;
                case "graveBook":return Carry(0x40000853)?"将手中的守墓人咒术书交给卡露拉。":n.Body;
                case "paleShop":
                    if(ShopSkipped) return "本轮没有需要补买或核对的商品。";
                    if(ShopNeeds=="") return "本轮商店已核对。";
                    return "确认已与尤莉雅交谈。需核对："+ShopNeeds+"。"+(shopChecks.Contains("隆道尔点字圣典")?
                        "圣典已交付就不用再买。无法确认时先查看卡露拉的商店。":"");
                case "yuria":
                    return facts.Sigils>=5?"已满足五印记条件。刷新祭祀场后与尤莉雅交谈。":
                        n.Body;
                case "londorBook":return Carry(Tome)?"已持有隆道尔点字圣典，保留给卡露拉。":n.Body;
                case "onion":
                    return Passed("cold")?"先确认杰克巴尔多是否已在教堂井里或冷冽谷厨房。已经见过他就核对本步，无需重打恶魔。"+n.Body:n.Body;
                case "well":
                    return HasCatarinaSet?"已持有整套卡塔利纳盔甲。打开幽邃教堂正门，出净身小教会右转，到井边交还四件。若他已在厨房，直接核对本步。":n.Body;
                case "hawkShield":return Done("grass") || Done("hawk")?"霍克伍德已离开祭祀场。先问铁匠安德烈，再查祭祀场外恶犬旁的墓碑。":n.Body;
                case "morion":return OrbeckAshes?"已有欧贝克的骨灰。回祭祀场交给尤莉雅换摩利安刃剑，别交给侍女。":n.Body;
                case "return2":case "raid2":case "kitchen":case "morionPact":case "seller":
                    return VerifyWindow(n)?WindowMessage(n):n.Body;
                case "pale2":
                    if(Done("watchers") && !Done("paleInv"))
                        return "只缺钩爪时可在这里补。"+n.Body+"若未在法兰击败白影，本轮无法靠这一次取得套装。";
                    return n.Body;
                case "paleSoul":
                    if(Carry(FireSoul)) return "已持有被污染的防火女灵魂，交给防火女即可。";
                    return "若防火女已有治愈选项，直接确认。否则用塔的钥匙登上祭祀场钟楼，取回灵魂交给她。";
                case "healSigil":
                    return (Carry(FireSoul)?"先把被污染的防火女灵魂交给防火女。":"")+
                        "找防火女治愈黑暗印记，确认尤莉雅已离开。若已敌对，直接核对本步。";
                case "darkTomes":
                    return Carry(Tome)?"把手中的隆道尔点字圣典交给卡露拉。她若拒绝，再问一次。":
                        "先核对卡露拉的奇迹商店。尚未交付时，确认圣典在手或尤莉雅仍在祭祀场。";
                default:return n.Body;
            }
        }
        static bool IsEarlierOffer(string key)=>key=="tongue" || key=="pledge" || key=="pledge30";

        static string Contribution(string tier,bool summon,bool contributed)
        {
            string price=tier=="pledge"?"累计 10 条发青舌头可领幻肢戒指。":"累计 30 条发青舌头可领蛆人杖。";
            return (summon?"召唤只需先献 1 条，可以稍后再补。":"")+
                (contributed?"此前的献舌计入总数。":"")+price+"按跨周目累计进度只补差额。本轮实际贡献并达到目标后再确认。";
        }
        public string ImmediateRisk(Road n)
        {
            switch(n.Id)
            {
                case "shadeStart1":case "shadeStart2":case "shadePeace1":case "shadePeace2":return n.Warning;
                case "healSigil":return (ShopSkipped||ShopConfirmed?"":"先核对尤莉雅商店。")+"治愈会让她离开并中断本轮篡火路线。";
                case "blackOrb":case "pledge":case "pledge30":
                    var visit=Scheduled(n);
                    if(Passed("tongue") || visit!=null && visit.Predecessors.Any(IsEarlierOffer)) return "";
                    goto case "tongue";
                case "tongue":return "向罗莎莉亚贡献发青舌头会中断希里丝支线。洗点和改变外貌不受影响。";
                case "saveAnri":return "击倒巡礼者会中断本轮婚礼。";
                case "anriHollow":return n.Warning;
                case "raid2":return "没确认救援就别派。小偷归来前不要进入地下监牢。";
                case "pale2":return "领取套装需要在同一周目完成两次入侵。";
                case "darkTomes":return "要保留伊莉娜的光明路线，请交给卡露拉。";
                default:return "";
            }
        }
        // A checklist item verifies the result of its assigned encounter.
        // The full acquisition guide remains available in the collection.
        static bool CheckReward(Step step)
        {
            string gate=step.RewardGates.FirstOrDefault();
            switch(gate)
            {
                case "pale":case "duel":case "orb":case "heyselInv":case "paleInv":
                case "pale2":case "paleSet":case "silver":case "creighton":case "bridgeLoot":case "leonEnd":
                case "pledge":case "pledge30":case "heyselGrub":break;
                case "horaceSet":case "anriSet":case "sunlessSet":case "leonSet":case "morneSet":
                case "blackIronSet":case "friedeSet":
                    step.Action="回传火祭祀场向侍女购买「"+step.Title+"」。";
                    if(!step.Review) step.Warning="";
                    return true;
                default:
                    if(step.Item.Id!=0x60000010) return false;
                    break;
            }
            if(gate=="duel" || gate=="pale2")
            {
                step.Where=gate=="duel"?"幽儿希卡教会":"离街废屋";
                step.Zone=Itinerary.Area(step.Where);
            }
            if(gate=="bridgeLoot") step.Where="冷冽谷伊鲁席尔";
            if(step.Item.Id==0x60000007) step.Where=step.Zone="传火祭祀场";
            if(step.Item.Kind=="肢体动作") step.Action="在动作栏核对「"+step.Title+"」，已习得即可确认。";
            else if(gate=="leonEnd" && step.Item.Zone=="传火祭祀场")
                step.Action="先查背包和仓库。若还缺「"+step.Title+"」，到传火祭祀场向侍女购买。";
            else step.Action=(gate=="heyselGrub"?"检查寝室蛆人的掉落，再":"")+"在背包或仓库核对「"+step.Title+"」，已领取即可确认。";
            step.Warning=step.Review?"记录不完整，先核对是否已取得。":"";
            return true;
        }

        // Filter guidance on the finished lap. Never let a later journey or
        // the full reference text introduce a prerequisite into this route.
        void GuideLap(IGrouping<int,Step> lapSteps)
        {
            var route=lapSteps.ToDictionary(x=>x.Key);
            bool HasStep(string key)=>route.ContainsKey(key);
            bool Any(params string[] keys)=>keys.Any(HasStep);
            bool first=lapSteps.Key==First;
            bool donated=first && Passed("tongue");
            bool rescuing=ProtectRescue(route);
            bool darkmoon=Any("i20002710","i20004f6a","i4036cb58","bowCheck");
            bool joining=HasStep("i20002710");
            bool anri=Any("anri2","findAnri","meet","pilgrim","saveAnri","assistAnri","wedding");
            string Warn(params string[] keys)=>string.Join("、",keys.Where(HasStep).Select(k=>route[k].Title));
            string Check(params string[] keys)
            {
                var names=Warn(keys);
                return names==""?"":"推进前核对「"+names+"」。";
            }
            foreach(var step in lapSteps)
            {
                if(step.Item!=null)
                {
                    if(map.NestRewards.TryGetValue(step.Item.Id,out var trade))
                    {
                        DescribeTrade(step,trade);
                        continue;
                    }
                    if(step.Item.Id==NestTrade.Call)
                    {
                        step.Action=CallAction(step);
                        if(!step.Review) step.Warning="";
                        continue;
                    }
                    var offer=Offering.For(step.Item.Id);
                    if(offer!=null && offer.Last.Contains(step.Item.Id) && route.TryGetValue(Step.For(offer.First),out var lower))
                        step.Order=Math.Max(step.Order,lower.Order+1);
                    if(offer?.Key=="sunlight" && (step.Item.Id==offer.First || offer.Last.Contains(step.Item.Id)))
                    {
                        // Visit the altar once before dropping off the balcony.
                        // This is a convenient order, not a gate on the ring.
                        if(!first || !Passed("armour")) step.Where=roads["barracks"].Fire;
                        if(route.TryGetValue(Step.For(0x20004e5e),out var ring))
                            ring.Order=Math.Max(ring.Order,step.Order+1);
                        if(!step.Review)
                        {
                            step.Warning="";
                            if(step.Item.Id!=offer.First && HasStep(Step.For(offer.First)))
                                step.Action="在同一座太阳祭坛继续补足到累计 30 枚太阳徽章。此前的 10 枚计入总数，只补差额。";
                        }
                        continue;
                    }
                    if(step.Item.Id==0x40357b68)
                    {
                        step.Where=step.Zone="传火祭祀场";step.StageFire="";
                        if(step.RewardGates.Contains("leonEnd"))
                            step.Action="核对罗莎莉亚的灵魂，找鲁道斯炼成阳光滋润。";
                        continue;
                    }
                    if(CheckReward(step) || step.Review) continue;
                    switch(step.Item.Name)
                    {
                        case "以剑立誓":
                            if(Any("duel","gotthard") && step.RewardGates.Any(k=>k=="duel"||k=="gotthard"))
                            { step.Where="幽儿希卡教会";step.Zone=Itinerary.Area(step.Where);step.Action="在教宗沙力万雾门外召唤后核对动作栏。"; }
                            break;
                    }
                    if(step.RewardGates.Any(k=>k=="quelanaBook"||k=="graveBook"||k=="darkTomes"))
                    {
                        step.Where=step.Zone="传火祭祀场";
                        step.Action="交付典籍后，向卡露拉购买「"+step.Title+"」。";
                        step.Warning="";
                    }
                    continue;
                }
                var n=roads[step.Key];
                if(first) step.Action=SpecificAction(n);
                if(first && MissingVisitor(n)) continue;
                string note=n.Warning;
                switch(step.Key)
                {
                    case "tree":
                        if(!HasStep("ludleth")) { step.Title="击败咒蚀大树";step.Action="进入庭院击败大树，点燃游魂穴居地营火。"; }
                        note=Check("mound");break;
                    case "roof":
                        if(!HasStep("exchange"))
                        {
                            step.Title="抵达祭祀场屋顶";
                            step.Action="向侍女购买塔钥匙，从楼上出口进入塔楼，沿桥走到中段，从破口跳上屋顶。";
                            note="";
                        }
                        break;
                    case "exchange":step.Action=NestAction(step);break;
                    case "eyes":note="";break;
                    case "road":step.Action="从聚落塔楼底层越过冰骑士开门，沿鸦人山道前进至路半边寨。";break;
                    case "wolf":if(!HasStep("bow") && !HasStep(Step.For(NestTrade.Thanks))) step.Action="从要塞遗迹向大门下坡，循右侧围墙找长梯。爬上去点火，向老狼祈祷。";break;
                    case "ruins":step.Action="从湖左侧、沙虫附近坡道进入地下遗迹，点亮恶魔遗迹和老王前厅。";break;
                    case "cold":step.Action="从沃尼尔后方出门，穿过长桥结界，点燃伊鲁席尔街道营火。";break;
                    case "church":step.Action="沿主街穿过喷火敌人和骑士，看到高台后从左边台阶进入教会点火。";break;
                    case "londo":step.Action="穿过教宗后院，上银骑士屋顶，转动圆塔升降梯到上层营火。";break;
                    case "capital":step.Action="从狱卒大厅走出山洞，穿过石桥，爬梯至破塔点火。";break;
                    case "yhorm":
                        step.Action="由破塔外侧长梯下行，通过石桥进入王座大厅。";
                        note=Check("cell");break;
                    case "twins":if(step.Predecessors.Contains("hodrick")) note="先帮助希里丝击败佛多林克，回祭祀场接受效忠。"+note;break;
                    case "midir":if(step.Predecessors.Contains("shira")) note="先在大阶梯顶端向希拉接下委托。"+note;break;
                    case "archive":step.Action="三位薪王都已击败后，在大书库门前的尸体拿钥匙，点火开门。";break;
                    case "bell":step.Action="由龙人灵庙出发，绕过蛇人和召唤师沿外侧栈道前进，在大钟楼旁边点火。";break;
                    case "oceiros":if(Has(0x60000020)) step.Action="穿过庭园尽头两名骑士守卫的入口，击败妖王。";break;
                    case "raid1":case "raidBoss":case "raid2":case "return2":
                        if(!first || !VerifyWindow(n)) step.Action=OutingInstruction(step);
                        break;
                    case "deacons":
                        if(!anri) step.Action="从近路穿过巨人大厅，绕到祭坛后方打倒主教群，取得小人偶。";
                        break;
                    case "watchers":note=Check("yuria","heysel","earlyGotthard","pale","paleInv");break;
                    case "fires":if(!Any("heysel","earlyGotthard","pale","paleInv")) step.Action="沿毒沼中的三处烟柱找到石台，依次熄灭祭火，开启大门。";break;
                    case "anri":if(!HasStep("sirris")) step.Action="与路半边寨营火旁的安里、霍拉斯分别交谈，直到对话重复。";break;
                    case "rosaria":note="";break;
                    case "tongue":note=ImmediateRisk(n);break;
                    case "pledge":case "pledge30":
                        bool prior=donated || step.Predecessors.Any(IsEarlierOffer);
                        bool summon=route.TryGetValue("heysel",out var gesture) && (!gesture.Optional || step.Optional) &&
                            !step.Predecessors.Contains("pledge");
                        step.Action=Contribution(step.Key,summon,prior);
                        note=prior?"":ImmediateRisk(roads["tongue"]);
                        break;
                    case "heysel":note="";break;
                    case "blackOrb":
                        if(donated || step.Predecessors.Any(IsEarlierOffer))
                        {
                            step.Action="点燃罪业之都营火或击败尤姆后，回罗莎莉亚寝室。与李奥纳德谈完，刷新后在罗莎莉亚身前拾取漆黑眼眸宝珠。";
                            note="";
                        }
                        break;
                    case "leonEnd":
                        note=HasStep("i40357b68")?"保留罗莎莉亚的灵魂用于炼成阳光滋润。":"";
                        break;
                    case "londorBook":if(!Any("healSigil","saveAnri")) note="";break;
                    case "paleShop":note="";break;
                    case "pale":
                        if(first && ShadeCombined) note="先确认赎罪后已恢复友好。";
                        break;
                    case "healSigil":if(first) note=ImmediateRisk(n);break;
                    case "wolnir":if(!Any("graveBook","i40256e08","i4027d350")) step.Action="从吊桥前的房间过桥，调查对侧大厅里的杯子，击败霸王沃尼尔。";break;
                    case "oldking":note=Check("cuculus");break;
                    case "pontiff":
                        step.Action="从下水道上厨房，经过银骑士大厅和屋外台阶，在雾门旁打开通往教会的近路。";
                        note=Check("saveAnri","pilgrim","creighton","pale2","gotthard","duel");break;
                    case "aldrich":
                        if(!HasStep("assistAnri")) step.Action="从营火上长阶，进入大厅拉开正门，再进入尽头雾门。";
                        break;
                    case "manor":note=rescuing?"暂缓进入地下监牢，先安排葛雷瑞特的救援。":"";break;
                    case "alva":case "dungeon":
                        note=rescuing?Check("kitchen","return2"):Check("kitchen");break;
                    case "kitchen":if(!rescuing && !step.Review) note="";break;
                    case "yorshka":
                        if(!darkmoon) step.Title="沿隐形桥抵达俘虏之塔";
                        step.Action="把旋转塔转到顶层，从下层出口沿隐形桥前进，落到右侧平台，点燃俘虏之塔营火。"+
                            (joining?"向幽儿希卡展示暗月誓约鞠躬，加入暗月之剑。":"");
                        note=darkmoon && HasStep("bowCheck")?"领取所需暗月奖励后再考虑圣铃。":"";
                        break;
                    case "kiln":note=Check("ludleth","anriSword","morion","coat");break;
                    case "morion":if(first && OrbeckAshes) note="";break;
                    case "hawkShield":if(first && (Passed("grass") || Passed("hawk"))) note="";break;
                    case "scholar":
                        if(HasStep("morionPact")) note="买齐魔法前，先找尤莉雅听完欧贝克的委托。"+note;
                        if(HasStep("seller")) note="先和欧贝克交谈，核对两枚戒指和动作。"+note;
                        break;
                    case "cinder":
                        step.Action="从初始之火的火炉沿坡道上行，击败薪王们的化身。";
                        if(HasStep("yuriaEnd")) step.Action=(HasStep("yuriaSummon")?"先在雾门外召唤尤莉雅。":"")+"击败薪王们的化身，让尤莉雅活到胜利。";
                        if(!Any("link","end","usurp")) note="";
                        break;
                    case "spear":note=Check("seeker","ledo","moaning");break;
                    case "awaken":step.Action="沿电梯上行到公主旁互动，场景变化后点燃寝房营火。";note=Check("lappEnd","monument","shira","shiraEnd");break;
                }
                if(n.Upgrade && n.Id.StartsWith("b") && route.TryGetValue(Step.For(PorcineShield),out var shield) &&
                    shield.Predecessors.Contains(n.Id))
                {
                    step.Action=n.Body.Replace("回祭祀场营火燃烧遗骨。","留 1 个多余的遗骨，在鸟巢换隶兽盾。");
                    note="先把营火升到 +10。";
                }
                if(bosses.Contains(step.Key))
                {
                    if(step.Predecessors.Contains("scroll")) note="先给欧贝克一份卷轴，避免他离开。"+note;
                    foreach(string check in new[]{"raidBoss","return2"})
                        if(route.TryGetValue(check,out var back) && back.OutingBoss==step.Key)
                        {
                            bool initial=check=="raidBoss";
                            string trip=initial?"第一次外出":"第二次外出";
                            step.Title+=" · 小偷"+trip;
                            note=(HasStep(initial?"raid1":"raid2")?"先派葛雷瑞特"+trip+"，再打这位首领。":
                                "葛雷瑞特已出发，战后回祭祀场确认归来。")+
                                (initial?"":"确认归来前别进监牢。")+note;
                        }
                }
                step.Warning+=note;
                if(step.DisplayLimit.Kind!=LimitKind.None) step.Warning=step.DisplayLimit.Label+"。"+step.Warning;
                if(first && VerifyWindow(n) && step.Action!=WindowMessage(n)) step.Warning=WindowMessage(n)+step.Warning;
            }
        }

        void RefreshQuestText()
        {
            IndexObjectives();
            foreach(var group in Steps.GroupBy(x=>x.Lap)) GuideLap(group);
        }
    }
}
