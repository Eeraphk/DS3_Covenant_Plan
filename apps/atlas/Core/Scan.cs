using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading;

namespace EmberAtlas
{
    internal sealed class Scan
    {
        public readonly List<Character> Players;
        public readonly DateTime SavedAt;
        public readonly bool Reused;
        public readonly long Elapsed;
        public readonly string VerifiedPath;

        // The only production path to the parser. It receives the re-read backup,
        // never the first buffer obtained from the original file.
        public Scan(string source, string folder, CancellationToken token, Action<string> progress, bool oneShot=false)
            : this(source,folder,token,progress,new Backup(oneShot),()=>Guard.Verify(oneShot)) { }

        internal Scan(string source,string folder,CancellationToken token,Action<string> progress,
                      Backup backup,Action check)
        {
            var clock=Stopwatch.StartNew();
            var snapshot=backup.Create(source,folder,token,progress);
            try
            {
                token.ThrowIfCancellationRequested();
                check();
                progress("备份已校验，正在读取副本中的角色与道具…");
                Players=Reader.Read(snapshot.Bytes,token);
                token.ThrowIfCancellationRequested();
                check();
                SavedAt=snapshot.SavedAt;
                Reused=snapshot.Reused;
                VerifiedPath=snapshot.Path;
                Elapsed=clock.ElapsedMilliseconds;
            }
            finally { Array.Clear(snapshot.Bytes,0,snapshot.Bytes.Length); }
        }
    }
}
