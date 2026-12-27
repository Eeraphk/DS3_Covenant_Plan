using System;
using System.Collections.Generic;
using System.IO;
using System.Globalization;
using System.Text;
using Microsoft.Win32;

namespace EmberAtlas
{
    // A point-in-time local snapshot. Never merge it into the user's manual journal.
    internal sealed class SteamProgress
    {
        // ACH00..ACH42. The schema, not the achievement number, determines the bit.
        static readonly string[] Ids=(
            "all link end usurp watchers yhorm aldrich twins forge infuse magic pyro faith rings gesture firemax estus "+
            "p20002738 p2000274c p20002756 p20002710 p20002760 p20002742 p20002724 p2000272e graves peak "+
            "gundyr vordt tree sage deacons wolnir pontiff dancer armour oldking oceiros champion wyvern nameless light ember"
        ).Split(' ');
        public readonly HashSet<string> Unlocked=new HashSet<string>();

        public static SteamProgress Read(uint account)
        {
            if(account==0 || account==uint.MaxValue) return null;
            try
            {
                string root=Registry.GetValue(@"HKEY_CURRENT_USER\Software\Valve\Steam","SteamPath",null) as string
                    ?? Registry.GetValue(@"HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node\Valve\Steam","InstallPath",null) as string;
                if(String.IsNullOrEmpty(root) || root.Length<3 || root[1]!=':' || (root[2]!='\\' && root[2]!='/') ||
                    new DriveInfo(root.Substring(0,1)).DriveType!=DriveType.Fixed) return null;
                var folder=Path.Combine(root,"appcache","stats");
                return Decode(FileBytes(Path.Combine(folder,"UserGameStatsSchema_374320.bin")),
                    FileBytes(Path.Combine(folder,"UserGameStats_"+account.ToString(CultureInfo.InvariantCulture)+"_374320.bin")));
            }
            catch(Exception e) when(e is IOException || e is UnauthorizedAccessException ||
                e is System.Security.SecurityException || e is ArgumentException || e is InvalidDataException ||
                e is NotSupportedException) { return null; }
        }

        static byte[] FileBytes(string path)
        {
            if((File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0) throw new InvalidDataException();
            using(var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete))
            {
                if(stream.Length<8 || stream.Length>262144) throw new InvalidDataException();
                using(var reader=new BinaryReader(stream)) return reader.ReadBytes((int)stream.Length);
            }
        }

        // Strict subset of binary KeyValues used by this game. Reject unknown types,
        // duplicate keys, truncated trees and future incompatible schemas as a whole.
        sealed class Tree : Dictionary<string,object>
        {
            static readonly Encoding Utf8=new UTF8Encoding(false,true);
            public T Field<T>(string key)
            {
                if(TryGetValue(key,out object value) && value is T result) return result;
                throw new InvalidDataException();
            }
            public static Tree Parse(byte[] data)
            {
                if(data.Length>262144) throw new InvalidDataException();
                int at=0;
                string Word()
                {
                    int end=Array.IndexOf(data,(byte)0,at);
                    if(end<0 || end-at>4096) throw new InvalidDataException();
                    string value=Utf8.GetString(data,at,end-at);
                    at=end+1;
                    return value;
                }
                Tree Branch(int depth)
                {
                    if(depth>12) throw new InvalidDataException();
                    var node=new Tree();
                    while(at<data.Length)
                    {
                        byte type=data[at++];
                        if(type==8) return node;
                        string key=Word();
                        if(key.Length==0 || node.ContainsKey(key)) throw new InvalidDataException();
                        if(type==0) node.Add(key,Branch(depth+1));
                        else if(type==1) node.Add(key,Word());
                        else if(type==2 && at<=data.Length-4) { node.Add(key,BitConverter.ToUInt32(data,at));at+=4; }
                        else throw new InvalidDataException();
                    }
                    throw new InvalidDataException();
                }
                var root=Branch(0);
                if(at!=data.Length || root.Count!=1) throw new InvalidDataException();
                return root;
            }
        }

        internal static SteamProgress Decode(byte[] schema,byte[] snapshot)
        {
            var stats=Tree.Parse(schema).Field<Tree>("374320").Field<Tree>("stats");
            var cache=Tree.Parse(snapshot).Field<Tree>("cache");
            if(cache.Field<uint>("PendingChanges")!=0 || stats.Count!=2) throw new InvalidDataException();
            var seen=new HashSet<int>();
            var result=new SteamProgress();
            foreach(string group in new[]{"1","2"})
            {
                var block=stats.Field<Tree>(group);
                if(block.Field<string>("type")!="ACHIEVEMENTS") throw new InvalidDataException();
                var bits=block.Field<Tree>("bits");
                uint mask=cache.ContainsKey(group)?cache.Field<Tree>(group).Field<uint>("data"):0;
                foreach(string key in bits.Keys)
                {
                    string name=bits.Field<Tree>(key).Field<string>("name");
                    if(!int.TryParse(key,NumberStyles.None,CultureInfo.InvariantCulture,out int bit) || bit>31 ||
                        key!=bit.ToString(CultureInfo.InvariantCulture) || name.Length!=5 || !name.StartsWith("ACH",StringComparison.Ordinal) ||
                        !int.TryParse(name.Substring(3),NumberStyles.None,CultureInfo.InvariantCulture,out int index) ||
                        index>=Ids.Length || !seen.Add(index)) throw new InvalidDataException();
                    if((mask&(1u<<bit))!=0) result.Unlocked.Add(Ids[index]);
                    mask&=~(1u<<bit);
                }
                if(mask!=0) throw new InvalidDataException();
            }
            if(seen.Count!=Ids.Length || (result.Unlocked.Contains("all") && result.Unlocked.Count!=Ids.Length))
                throw new InvalidDataException();
            return result;
        }
    }
}
