using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace EmberAtlas
{
    // One entry per distinct story action, including alternate paths and shared stops.
    // Opening conditions describe the game. The planner's Predecessors may also include
    // detours, reminders and preferred ordering, so they cannot stand in for these.
    internal sealed class QuestLife
    {
        public readonly string Open, Card, Until, Post, After, Recovery;
        QuestLife(string[] row)
        {
            Open=row[1];Until=row[3];Post=row[4];Recovery=row[6];
            string heading;
            switch(Post)
            {
                case "yes":heading="结局后可做";break;
                case "if":heading="结局后可补";break;
                case "no":heading="结局后不能补";break;
                case "check":heading="结局后先核对";break;
                case "after":heading="结局后领取";break;
                default:throw new InvalidDataException("未知结局后状态 "+row[0]);
            }
            Card=row[2]=="-"?heading:row[2];
            After=heading+(row[5]=="-"?"":" · "+row[5]);
        }

        public static void Load(Itinerary map)
        {
            var remaining=new HashSet<string>(map.Quests.SelectMany(q=>q.Nodes));
            foreach(var row in Tables.Read("lifecycle",7))
            {
                string id=row[0];
                if(!remaining.Remove(id) || row.Any(string.IsNullOrWhiteSpace) || row[1]=="-" || row[6]=="-" ||
                    row[3]=="@" && map.Roads[id].Until=="" || row[4]!="yes" && row[5]=="-" ||
                    row[4]=="no" && (row[2]=="-" || row[3]=="-"))
                    throw new InvalidDataException("支线时限重复、缺失或无对应节点 "+id);
                map.Roads[id].Life=new QuestLife(row);
            }
            if(remaining.Count>0) throw new InvalidDataException("缺少支线时限 "+string.Join("、",remaining));
        }
    }

    internal sealed class NodeWindow
    {
        public readonly string Start, Due, After, Recovery, Card;
        public readonly QuestLimit Marker;
        public readonly bool Check, Closed;
        public NodeWindow(QuestLife rule,QuestLimit marker,string card,string due,bool check,bool closed,bool rescue)
        {
            Marker=marker;Check=check;Closed=closed;
            Start="开始 · "+rule.Open;
            Due=due;
            After=rescue?"结局后仍可打这位首领，但不能补救小偷。":
                closed && rule.Post=="if"?"结局后不能补 · 本轮已过触发时机，先核对当时是否做过":rule.After;
            Recovery="补救 · "+rule.Recovery;
            Card=card;
        }
        public string Text=>Start+"\n"+Due+"\n"+After+"\n"+Recovery;
    }

    internal sealed partial class Planner
    {
        // A prerequisite can have a deadline for this reward without expiring
        // independently. Keep that distinction out of Deadline() and the allocator.
        QuestLimit RouteMarker(Road n,QuestLimit timing,Func<string,bool> via)
        {
            switch(n.Id)
            {
                case "paleSoul":case "healSigil":
                    return via("paleInv")?TimingFor(roads["paleInv"]):new QuestLimit();
                case "tongue":
                    return via("heysel")?TimingFor(roads["heysel"]):new QuestLimit();
                case "silver":
                    if(via("creighton")) return TimingFor(roads["creighton"]);
                    break;
                case "shadeStart1":return TimingFor(roads["paleInv"]);
                case "shadeStart2":return TimingFor(roads["pale2"]);
                case "midir":if(via("shiraEnd")) return TimingFor(roads["shiraEnd"]);break;
                case "hag":
                    var gate=Limits[n.Until];
                    return new QuestLimit(n.Until,gate.fire,gate.name,LimitKind.Hard);
            }
            return timing;
        }

        public QuestLimit Marker(QuestState story,Road n,int? journey=null)
        {
            bool current=!journey.HasValue || journey==First;
            var step=current?Scheduled(n):Steps.FirstOrDefault(s=>s.Lap==journey && s.Key==n.Id);
            if(step!=null && (story==null || !current || story.Active(n))) return step.DisplayLimit;
            // A reference in another NPC's guide is not necessarily on that route.
            var path=story==null?Array.Empty<Road>():story.Chain.Length==0?story.FullChain:story.Chain;
            return RouteMarker(n,step?.Timing??TimingFor(n),key=>path.Contains(n) && path.Any(r=>r.Id==key));
        }

        public NodeWindow Life(QuestState story,Road n,int? journey=null)
        {
            var rule=n.Life;
            var marker=Marker(story,n,journey);
            string card=rule.Card;
            string due=rule.Until=="-"?"最晚 · 开始下一周目之前":rule.Until=="@"?marker.Label:rule.Until;
            if(marker.Kind==LimitKind.Hard)
            {
                switch(n.Id)
                {
                    case "paleSoul":case "healSigil":
                        card="最晚·监视者前";
                        due=marker.Label+"，先取魂、治愈印记，再击退法兰白影";
                        break;
                    case "tongue":
                        card="最晚·监视者前";
                        due=marker.Label+"，先为升阶献舌，再召唤海泽尔";
                        break;
                    case "silver":
                        card="最晚·教宗前";
                        due=marker.Label+"，先在大桥助战，再去墓园击退克雷顿";
                        break;
                }
            }
            // Endings earned on another character or journey do not close this one.
            // A passed milestone only asks for verification, never marks the node.
            bool current=!journey.HasValue || journey==First;
            bool pending=current && !Passed(n.Id);
            bool rescue=bosses.Contains(n.Id) && (current?Scheduled(roads["return2"]):
                Steps.FirstOrDefault(s=>s.Lap==journey && s.Key=="return2"))?.OutingBoss==n.Id;
            if(rescue)
            {
                card="救援·进监牢前";
                due="救小偷 · 第二次派出后打，进监牢前确认归来";
            }
            if(pending && (n.Id=="raidBoss" || n.Id=="return2") && Scheduled(n)?.NewVictory.Length>0)
            {
                card="回祭祀场核对";
                due=n.Id=="return2"?"已有新战果，进监牢前回祭祀场核对小偷是否归来":
                    "已有新战果，回祭祀场核对首次归来";
            }
            bool pastGate=pending && marker.Kind==LimitKind.Hard && Closed(marker.Event);
            bool pastEnding=pending && rule.Post=="no" && PastEnd;
            bool check=pastGate || pastEnding || pending && story?.PendingCheck(n)==true;
            bool closed=pastEnding || pastGate && !Conflicting(marker.Event) && (HardStops.Contains(n.Id) || n.Id=="hag");
            if(closed)
            {
                due="已过节点，先核对 · "+due;
                if(rule.Post=="no" || rule.Post=="if") card="已过节点·核对";
            }
            return new NodeWindow(rule,marker,card,due,check,closed,rescue && rule.Post=="yes");
        }

        public bool DueBefore(QuestState q,Road n,string key)
        {
            if(key=="dungeon" && (n.Id=="raid2" || n.Id=="return2") && !ProtectRescue(currentActions)) return false;
            if((n.Id=="raid1" || n.Id=="raid2") && key!="" && Scheduled(n)?.OutingBoss==key) return true;
            if(Marker(q,n).Event==key) return true;
            if(Itinerary.Finals.Contains(key))
                return n.Id=="eyesPickup" || n.Id=="eyes" || n.Id=="wedding";
            if(currentActions.TryGetValue(key,out var gate) && gate.Predecessors.Contains(n.Id))
                return n.Id=="scroll" && bosses.Contains(key) || n.Id=="hodrick" && key=="twins" ||
                    n.Id=="shira" && key=="midir" || n.Id=="patches" && key=="rosaria" ||
                    n.Id=="giant" && key=="ashes";
            return false;
        }
    }
}
