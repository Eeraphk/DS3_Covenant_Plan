using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal sealed partial class Planner
    {
        // Only explicit current-cycle evidence is allowed into the progress map.
        // Keep the root of each deduction so undo is just a fresh calculation.
        readonly Dictionary<string,string> inferredFrom=new Dictionary<string,string>();
        readonly Dictionary<string,string> inventoryProof=new Dictionary<string,string>();
        void ReadJourney()
        {
            passed.UnionWith(hero.Completed);
            if(CanRead)
            {
                passed.UnionWith(facts.Dead);
                passed.UnionWith(facts.Picked);
                passed.UnionWith(facts.StoryEvents);
                if(player.WatchersDefeated==true) passed.Add("watchers");
                foreach(var pair in Itinerary.Stops)
                    // The Archives fire is outside the locked door.
                    if(pair.Key!="archive" && facts.Fires.Contains(pair.Value)) passed.Add(pair.Key);
            }
            if(player==null || player.KeysUncertain) return;
            void ItemProof(string key,int item,string meaning)
            {
                if(Carry(item) && passed.Add(key)) inventoryProof[key]=meaning;
            }
            ItemProof("paleSoul",FireSoul,"持有防火女灵魂，交付请另核对");
            ItemProof("londorBook",Tome,"持有隆道尔点字圣典");
            if(!player.UnclearItems.Contains(0x400001ea))
            {
                if(facts.Sigils>=1 && passed.Add("yoel")) inventoryProof["yoel"]="持有黑暗印记";
                if(facts.Sigils>=5 && passed.Add("yuria")) inventoryProof["yuria"]="五印记已确认 · 对话请另核对";
                if(facts.Sigils>=8 && passed.Add("wedding")) inventoryProof["wedding"]="持有八个黑暗印记";
            }
            // Ordinary boss souls and past acquisitions can cross journeys.
            ItemProof("watchers",0x4000084b,"持有监视者柴薪");
            ItemProof("aldrich",0x4000084c,"持有艾尔德利奇柴薪");
            ItemProof("yhorm",0x4000084d,"持有尤姆柴薪");
            ItemProof("twins",0x4000084e,"持有双王子柴薪");
            ItemProof("emma",0x40000836,"持有洛斯里克小环旗");
            ItemProof("pilgrim",0x4000085b,"持有定约剑");
            ItemProof("deacons",0x400007d5,"持有小人偶");
            ItemProof("tree",0x40000857,"持有冶炼炉");
            ItemProof("eyesPickup",0x4000085a,"持有防火女的眼眸");
            ItemProof("blackOrb",0x40000073,"持有漆黑眼眸宝珠");
        }

        void InferJourney()
        {
            void Add(string from,params string[] keys)
            {
                string root=inferredFrom.TryGetValue(from,out var source)?source:from;
                foreach(string key in keys)
                    if(passed.Add(key)) inferredFrom[key]=root;
            }
            if(hero.Ending=="over") Add("本轮已选结局","cinder");
            if(passed.Contains("pyroBooks")) Add("旧版两本咒术书记录","quelanaBook","graveBook");
            if(passed.Contains("shop/隆道尔点字圣典")) Add("商店核对","londorBook");
            if(passed.Contains("darkTomes")) Add("darkTomes","londorBook");
            if(CanRead)
            {
                foreach(var point in JourneyStage.MainPoints)
                    if(facts.Fires.Contains(point.Name) && bosses.Contains(point.Key))
                        Add(point.Name+"营火",point.Key);
                if(facts.Fires.Contains("大书库")) Add("大书库门外营火","armour");
                if(facts.Fires.Contains("冷冽谷伊鲁席尔")) Add("冷冽谷入口营火","wolnir");
                if(facts.Fires.Contains("老王前厅")) Add("老王前厅营火","cat");
                if(facts.Fires.Contains("俘虏之塔")) Add("俘虏之塔营火","pontiff");
                if(facts.Fires.Contains("无火的祭祀场")) Add("无火的祭祀场营火","twins");
            }
            // Explicit unavoidable gates in normal play, not the recommended
            // order of the guide. In particular Dancer can be fought early
            // and the Dreg Heap can be entered from the painting.
            foreach(var n in roads.Values.OrderByDescending(r=>r.Rank))
            {
                var key=n.Id;
                if(!passed.Contains(key)) continue;
                switch(key)
                {
                    case "end":Add(key,"eyes","cinder");break;
                    case "link":case "usurp":Add(key,"cinder");break;
                    case "cinder":Add(key,"kiln");break;
                    case "kiln":case "oath":Add(key,"twins");break;
                    case "twins":Add(key,"archive");break;
                    case "archive":Add(key,"armour","aldrich","yhorm","watchers");break;
                    case "eyes":Add(key,"eyesPickup");break;
                    case "eyesPickup":Add(key,"champion");break;
                    case "leonEnd":Add(key,"aldrich","blackOrb");break;
                    case "blackOrb":Add(key,"capital","tongue");break;
                    case "heyselGrub":Add(key,"watchers","aldrich","yhorm");break;
                    case "pledge30":Add(key,"pledge");break;
                    case "pledge":case "heysel":Add(key,"tongue");break;
                    // Only the same merchant's unavoidable steps. Neither rescue method
                    // nor a particular boss is implied by finding him back at Firelink.
                    case "raid3":Add(key,"return2");break;
                    case "return2":Add(key,"raid2");break;
                    case "raid2":Add(key,"firstback");break;
                    case "firstback":Add(key,"raidBoss");break;
                    case "raidBoss":Add(key,"raid1");break;
                    case "raid1":Add(key,"loretta");break;
                    case "loretta":Add(key,"thief");break;
                    case "morion":Add(key,"morionPact");break;
                    case "morionPact":Add(key,"orbeck","yuria");break;
                    // The four scrolls prove recruitment, not the separate gifts.
                    case "scholar":Add(key,"scroll","jailer");break;
                    case "scroll":Add(key,"orbeck");break;
                    case "hodrick":Add(key,"aldrich","tree");break;
                    case "ludleth":Add(key,"tree");break;
                    case "aldrich":case "reserve":case "londo":case "wedding":Add(key,"pontiff");break;
                    case "pontiff":case "silver":case "creighton":case "cold":case "pale2":
                    case "dungeon":case "capital":case "yhorm":case "alva":Add(key,"wolnir","deacons");break;
                    case "deacons":case "chapel":Add(key,"sage");break;
                    case "cat":case "wolnir":case "oldking":Add(key,"watchers");break;
                }
                // A route through an area proves access, never a lit fire,
                // a conversation, a covenant tier or a collected reward.
                foreach(string dep in n.Needs)
                    if(roads[dep].Travel && !(key=="heap" && dep=="kiln")) Add(key,dep);
            }
            if(!passed.Contains("home"))
            {
                var source=new[]{"wall","vordt","settle","road","woods","keep","chapel","watchers","cat","cold","dungeon","castle","archive"}
                    .FirstOrDefault(passed.Contains);
                if(source!=null) Add(source,"home");
            }
        }

        public bool Conflicting(string key)=>facts.Uncertain.Contains(key) ||
            key=="watchers" && CanRead && player.WatchersDefeated==false && passed.Contains(key);
        bool KeyNeedsCheck(string key)
        {
            if(player==null) return false;
            int id=key=="eyesPickup"?0x4000085a:key=="blackOrb"?0x40000073:0;
            return id!=0 && (player.KeysUncertain || player.UnclearItems.Contains(id));
        }
        public bool Inferred(string key)=>inferredFrom.ContainsKey(key);
        public string StatusOf(string key)
        {
            if(Conflicting(key)) return "待核对 · "+Source(key);
            if(Inferred(key) || key=="paleShop" && ShopSkipped) return Source(key);
            return "已完成 · "+Source(key);
        }
        public string Source(string key)
        {
            if(key=="paleShop" && ShopSkipped) return "无需补买";
            if(hero.Completed.Contains(key) || key=="paleShop" && ShopConfirmed) return "手动确认";
            if(inventoryProof.TryGetValue(key,out string proof)) return proof;
            if(inferredFrom.TryGetValue(key,out string root))
                return "由「"+(roads.TryGetValue(root,out var n)?n.Title:root)+"」推断";
            return passed.Contains(key)?"本轮存档记录":"待核对";
        }
        string WindowClosed(Road n)
        {
            if(Conflicting(n.Until)) return "本轮记录不一致，先核对「"+roads[n.Until].Title+"」和已获奖励。";
            string prefix=inferredFrom.ContainsKey(n.Until)?Source(n.Until)+"，":"";
            return prefix+"已过「"+roads[n.Until].Title+"」。";
        }
    }
}
