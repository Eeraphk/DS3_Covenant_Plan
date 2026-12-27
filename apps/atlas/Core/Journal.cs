using System;
using System.IO;
using System.Text;
using System.Security.Cryptography;
using System.Collections.Generic;
using System.Linq;
using System.Web.Script.Serialization;

namespace EmberAtlas
{
    // Only local planning choices and item IDs. Account confirmations are never
    // inferred from any one character, never sent to the farming application.
    internal sealed class Journal
    {
        public int Version=1;
        public List<string> Unlocked=new List<string>();
        public Dictionary<string,HeroPlan> Heroes=new Dictionary<string,HeroPlan>();
    }

    internal sealed class HeroPlan
    {
        public string Identity="", Stamp="";
        public long Saved;
        public int Level, Lap, Goal;
        public bool Compact, Extras, TryShade;
        public List<string> PinnedQuests=new List<string>(), ExtraJourneys=new List<string>();
        public int Dlc=3;
        public List<int> Tracked=new List<int>(), Seen=new List<int>(), Manual=new List<int>();
        public List<string> Defeated=new List<string>();
        // The reserved boss comes first, followed by other unconfirmed fights at dispatch.
        public List<string> FirstOuting=new List<string>(), SecondOuting=new List<string>();
        public List<string> Completed=new List<string>(), Deferred=new List<string>();
        public string Ending="", Priority="";
        public int ManualLap;
        public bool Inactive;

        public HeroPlan WithExtra(string id)
        {
            var preview=(HeroPlan)MemberwiseClone();
            preview.ExtraJourneys=new List<string>(ExtraJourneys){id};
            return preview;
        }

        public void ResetJourney()
        {
            // Infusions and the top reinforcement are lifetime checks for this character.
            Completed.RemoveAll(x=>!x.StartsWith("inf",StringComparison.Ordinal) && x!="forge");
            Deferred.Clear(); Defeated.Clear();
            FirstOuting.Clear(); SecondOuting.Clear();
            PinnedQuests.Clear(); ExtraJourneys.Clear();
            Ending=Priority=""; ManualLap=0; TryShade=false;
        }

        public bool Collected(int id) => Seen.Contains(id)||Manual.Contains(id);
        public int Number => Lap>0?Lap:Math.Max(ManualLap,1);
        public static void Set<T>(List<T> values,T key,bool included)
        {
            if(!included) values.Remove(key);
            else if(!values.Contains(key)) values.Add(key);
        }

        internal bool IsValid()
        {
            return PinnedQuests!=null && ExtraJourneys!=null &&
                !PinnedQuests.Concat(ExtraJourneys).Any(String.IsNullOrEmpty) && Tracked!=null && Seen!=null && Manual!=null && Completed!=null && Deferred!=null &&
                Defeated!=null && FirstOuting!=null && SecondOuting!=null &&
                Goal>=0 && Goal<=2 && Dlc>=0 && Dlc<=3 && Lap>=0 && Lap<=8 &&
                ManualLap>=0 && ManualLap<=8 && Identity!=null && Stamp!=null &&
                new[]{"","link","end","usurp","over"}.Contains(Ending) &&
                new[]{"","sirris","heysel"}.Contains(Priority) &&
                !Completed.Any(String.IsNullOrEmpty) && !Deferred.Any(String.IsNullOrEmpty);
        }
    }

    internal sealed class JournalStore
    {
        readonly string folder;
        string path,slot,identity,stamp;
        DateTime time;
        Character player;
        List<Entry> entries;
        public Journal Account { get; private set; }=new Journal();
        public HeroPlan Plan { get; private set; }=new HeroPlan();
        public bool Pending { get; private set; }
        public bool Failed { get; private set; }
        public bool Guest => player==null;
        const int Limit=1024*1024;
        static JavaScriptSerializer Serializer()=>new JavaScriptSerializer{MaxJsonLength=Limit,RecursionLimit=16};
        public JournalStore(string location) { folder=location; }
        static string Hash(string s)
        {
            using(var hash=SHA256.Create())
                return BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(s))).Replace("-","");
        }

        public void Bind(string source,string receipt,DateTime saved,Character who,List<Entry> rows,
                         IEnumerable<Character> roster)
        {
            Pending=false;
            slot=who.Index.ToString(System.Globalization.CultureInfo.InvariantCulture);
            identity=Hash(who.Name); stamp=Hash(Path.GetFileName(receipt)); time=saved;
            player=who; entries=rows;
            // The changing backup file hash must not act as an account identifier.
            string key=Hash(Path.GetFullPath(source).ToUpperInvariant());
            if(path!=key)
            {
                Account=new Journal(); path=key; Failed=false;
                try
                {
                    if(folder!=null && File.Exists(CheckedFile()))
                    {
                        string file=CheckedFile();
                        if(new FileInfo(file).Length>Limit) throw new InvalidDataException();
                        var obj=Serializer().Deserialize<Journal>(File.ReadAllText(file,Encoding.UTF8));
                        if(obj==null || obj.Version!=1 || obj.Unlocked==null || obj.Heroes==null ||
                           obj.Heroes.Count>10 || obj.Unlocked.Count>43 || obj.Unlocked.Any(String.IsNullOrEmpty) ||
                           obj.Unlocked.Distinct().Count()!=obj.Unlocked.Count ||
                           obj.Heroes.Any(pair=>pair.Value==null || !pair.Value.IsValid())) throw new InvalidDataException();
                        Account=obj;
                    }
                }
                catch(Exception ex) when(Recoverable(ex)) { Failed=true; }
            }
            foreach(var other in Account.Heroes)
                if(!roster.Any(c=>c.Index.ToString()==other.Key) && other.Value.Saved<=time.Ticks)
                    other.Value.Inactive=true;
            HeroPlan prior;
            if(Account.Heroes.TryGetValue(slot,out prior))
            {
                bool regression=prior.Lap==who.Journey && who.HistoryReadable &&
                    prior.Defeated.Except(who.Facts.Dead).Except(who.Facts.Uncertain).Any();
                Pending=prior.Identity!=identity || prior.Inactive || prior.Level>who.Level ||
                    prior.Lap>who.Journey || time.Ticks<prior.Saved || regression ||
                    (prior.Stamp!=stamp && time.Ticks==prior.Saved);
            }
            if(Pending)
            {
                // Never write the pending character into an existing slot before a decision.
                Plan=new HeroPlan();
                Observe();
                return;
            }
            Choose(true);
        }

        public void Choose(bool reuse)
        {
            HeroPlan old;
            Plan=reuse && Account.Heroes.TryGetValue(slot,out old)?old:new HeroPlan();
            Pending=false;
            if(Plan.Number!=player.Journey && player.Journey>0 || Plan.Lap>0 && player.Journey==0)
            {
                var carry=player.Journey==Plan.Number+1?Plan.ExtraJourneys.ToArray():new string[0];
                Plan.ResetJourney();
                Plan.PinnedQuests.AddRange(carry);
            }
            Observe();
            Account.Heroes[slot]=Plan;
            Save();
        }

        void Observe()
        {
            Plan.Lap=player.Journey;
            Plan.Identity=identity; Plan.Level=player.Level; Plan.Saved=time.Ticks; Plan.Stamp=stamp; Plan.Inactive=false;
            if(player.HistoryReadable) Plan.Defeated=player.Facts.Dead.ToList();
            Plan.Deferred.RemoveAll(k=>Plan.Completed.Contains(k) || Plan.Defeated.Contains(k) || player.Facts.Picked.Contains(k));
            var seen=new HashSet<int>(Plan.Seen);
            foreach(var e in entries.Where(e=>e.Status==State.Held || e.Status==State.Former)) seen.Add(e.Item.Id);
            Plan.Seen=seen.OrderBy(x=>x).ToList();
            var fulfilled=new HashSet<string>(entries.Where(e=>e.Status==State.Held).Select(e=>Step.For(e.Item.Id)));
            Plan.Deferred.RemoveAll(fulfilled.Contains);
        }

        public void ResetCharacter()
        {
            if(Pending) return;
            if(Guest) Plan=new HeroPlan();
            else Choose(false);
        }

        string CheckedFile()
        {
            return Backup.ValidateLocal(Path.Combine(folder,path+".json"));
        }

        static bool Recoverable(Exception ex) => ex is IOException || ex is UnauthorizedAccessException ||
            ex is ArgumentException || ex is InvalidOperationException || ex is InvalidDataException ||
            ex is FormatException || ex is OverflowException || ex is System.Security.SecurityException ||
            ex is NotSupportedException || ex is System.Reflection.TargetInvocationException;

        public void Save()
        {
            if(Guest || Pending || Failed || folder==null) return;
            try
            {
                string target=CheckedFile();
                Directory.CreateDirectory(Backup.ValidateLocal(folder));
                string temp=Backup.ValidateLocal(Path.Combine(folder,Guid.NewGuid().ToString("N")+".tmp"));
                bool own=false;
                try
                {
                    byte[] bytes=Encoding.UTF8.GetBytes(Serializer().Serialize(Account));
                    if(bytes.Length>Limit) throw new InvalidDataException();
                    using(var output=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                    { own=true; output.Write(bytes,0,bytes.Length); output.Flush(true); }
                    if(File.Exists(target)) File.Replace(temp,target,null);
                    else File.Move(temp,target);
                    own=false;
                }
                finally { if(own) File.Delete(temp); }
            }
            catch(Exception ex) when(Recoverable(ex)) { Failed=true; }
        }
    }
}
