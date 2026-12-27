using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
namespace EmberAtlas
{
    internal static partial class Tests
    {
        static partial void CatalogReport(Character c);
        static void VerifyUnchanged(string source,Scan scan)
        {
            Guard.RequireExit();
            Check(new FileInfo(scan.VerifiedPath).Length==Reader.SaveSize &&
                Path.GetFileNameWithoutExtension(scan.VerifiedPath).Length==64,
                "two Windows copies and published backup verified by scanner");
            Check(File.GetLastWriteTime(source)==scan.SavedAt,"original last-write timestamp unchanged");
        }
        static void Report(Scan scan)
        {
            Guard.RequireExit();
            foreach(var c in scan.Players)
            {
                Console.WriteLine("Slot {0} · cycle {1} · history {2} · key table {3}",
                    c.Index+1,c.Journey,c.HistoryReadable,!c.KeysUncertain);
                CatalogReport(c);
            }
            Guard.RequireExit();
        }
    }
}
