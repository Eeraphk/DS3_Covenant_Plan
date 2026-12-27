using System;
using System.Linq;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void Write(byte[] a, int p, int n)
        {
            Buffer.BlockCopy(BitConverter.GetBytes(n),0,a,p,4);
        }
        static void TextAt(byte[] a, int p, string s)
        {
            Encoding.Unicode.GetBytes(s,0,s.Length,a,p);
        }

        // Deliberately incomplete, non-playable test blocks. No game data or files.
        static byte[] ExampleSlot(string name,int ring,bool full)
        {
            var b=new byte[786436];
            Write(b,0,786432); Write(b,4,98);
            const int ga=112;
            int stats=ga+6144*8+(full?104:0);
            TextAt(b,stats+120,name); Write(b,stats+96,50);
            int inv=stats+0x31c, box=inv+0x8924+4+0x190, gesture=box+0x880c;
            int ng=gesture+0xa4+4+0x8e;
            int flags=gesture+0xa4+4+0xcbb;
            Write(b,0x10,0x6c); Write(b,0x14,flags-4-0x6c);
            Write(b,0x30,ng-4); Write(b,0x34,8);
            Write(b,0x38,flags-4); Write(b,0x3c,0x33e00); Write(b,0x40,flags-4+0x33e00);
            b[flags+5]=(byte)(full?8:32);
            Write(b,inv-4,full?5:3);
            Write(b,inv,unchecked((int)0xa0000000)+ring);
            Write(b,inv+4,0x20000000+ring); Write(b,inv+8,1);
            for(int i=0;i<41;i++) Write(b,gesture+i*4,(i<<16)+2*(i+1)+(i==16||i>32?0:1));
            if (full)
            {
                int h=unchecked((int)0x80800001);
                Write(b,ga,h); Write(b,ga+4,6070210);
                Write(b,ga+60,h+1); Write(b,ga+64,6070004);
                Write(b,inv+16,h); Write(b,inv+20,6070210); Write(b,inv+24,1);
                Write(b,inv+16*1919,h+1); Write(b,inv+16*1919+4,6070004); Write(b,inv+16*1919+8,1);
                Write(b,stats+700,h); Write(b,stats+612,6070210);
                Write(b,box-4,1); Write(b,box+80,unchecked((int)0xb0000000)+1300000);
                Write(b,box+84,0x40000000+1300000); Write(b,box+88,1);
                Write(b,box+92,0x85);
                Write(b,inv+0x7800,1);
                Write(b,inv+0x7804,unchecked((int)0xb0000000)+2013);
                Write(b,inv+0x7808,0x40000000+2013); Write(b,inv+0x780c,1);
                Write(b,ng,2); b[flags+859]=1;
                b[flags+88324]=8; // Longbow
            }
            return b;
        }
        static byte[] Fixture(bool allSlots=false)
        {
            var all=new byte[Reader.SaveSize];
            Write(all,0,0x34444e42); Write(all,12,12); Write(all,16,64); Write(all,32,32);
            Write(all,40,768); all[48]=1; Encoding.ASCII.GetBytes("00000001",0,8,all,24);
            int start=768;
            for(int i=0;i<12;i++)
            {
                int block=64+i*32, size=i<10?786480:i==10?393264:1048640;
                Write(all,block,80); Write(all,block+4,-1); Write(all,block+8,size);
                Write(all,block+16,start); Write(all,block+20,448+26*i);
                TextAt(all,448+26*i,"USER_DATA"+i.ToString("000"));
                if(i==0 || i==3 || i==10 || (allSlots && i<10))
                {
                    var plain=i==10?new byte[393220]:ExampleSlot("同名",i==0?20001:20000,i==0 || (allSlots && i%2==0));
                    if(i==10)
                    {
                        Write(plain,0,393216); Write(plain,4,39);
                        foreach(int j in allSlots?Enumerable.Range(0,10):new[]{0,3})
                        {
                            plain[4248+j]=1;
                            TextAt(plain,4258+j*554,"同名");
                            Write(plain,4258+j*554+34,50);
                        }
                    }
                    using(var aes=Aes.Create())
                    using(var enc=aes.CreateEncryptor(new byte[]{253,70,77,105,94,105,163,154,16,227,25,167,172,232,183,250},new byte[16]))
                    {
                        var cipher=enc.TransformFinalBlock(plain,0,plain.Length);
                        Buffer.BlockCopy(cipher,0,all,start+32,cipher.Length);
                    }
                }
                using(var md=MD5.Create()) Buffer.BlockCopy(md.ComputeHash(all,start+16,size-16),0,all,start,16);
                start+=size;
            }
            return all;
        }
        static void SlotTests()
        {
            var data=Fixture();
            var sw=Stopwatch.StartNew();
            var players=Reader.Read(data,CancellationToken.None);
            var db=new Catalog();
            var results=db.Compare(players[0]);
            Console.WriteLine("Fixture: parse + catalog + comparison {0}ms",sw.ElapsedMilliseconds);
            Check(players.Count==2 && players[1].Index==3 && players[0].Journey==3 && players[1].Journey==1,"roster slots and cycle");
            var filled=Fixture(true);
            sw.Restart();
            var ten=Reader.Read(filled,CancellationToken.None);
            Check(ten.Count==10 && ten.Select(c=>c.Index).SequenceEqual(Enumerable.Range(0,10)) &&
                ten.All(c=>c.Owned.ContainsKey(6070000)==(c.Index%2==0)),"all ten slots independently decoded");
            Console.WriteLine("Full ten-character mock roster in {0} ms",sw.ElapsedMilliseconds);
            Check(players[0].Owned.ContainsKey(0x20000000+20001) && !players[1].Owned.ContainsKey(0x20000000+20001)
                && !players[0].Owned.ContainsKey(0x20000000+20000),"same names, separate rings");
            var sword=results.Single(e=>e.Item.Id==6070000);
            Check(sword.Evidence.Contains("锋利 +10") && sword.Evidence.Contains("背包 +4") &&
                  sword.Evidence.Contains("已装备"),"hand + sparse slots + reinforcement + infusion");
            Check(results.Single(e=>e.Item.Name=="灵魂箭").Evidence=="仓库","storage-only spell");
            Check(db.Compare(players[0],true).Single(x=>x.Item.Name=="塔的钥匙").Evidence=="贵重物品",
                "key item table");
            var sample=new Character();
            Reader.Note(sample,0x40000000+94,"背包");
            for(int i=0;i<4;i++) Reader.Note(sample,0x10000000+900000+1000*i,"已装备");
            Check(sample.Owned.Count==0,"blood message animation and four bare armor slots filtered");
            Reader.Note(sample,0x40000000+372,"背包",2);
            Reader.Note(sample,0x40000000+372,"仓库",8);
            Reader.Note(sample,400100,"背包",20);
            var extra=db.Compare(sample,true);
            Check(extra.Count==212 && extra.Count(e=>e.Status==State.Held)==2 &&
                extra.Single(e=>e.Item.Name=="约定之证").Evidence.Contains("仓库 ×8") &&
                extra.Single(e=>e.Item.Name=="火箭").Evidence.Contains("背包 ×20"),"quantities and ammo IDs");
            var invalidKey=new byte[4+16*128];
            Write(invalidKey,0,1);
            Reader.ReadKeys(invalidKey,0,sample);
            Check(db.Compare(sample,true).Single(x=>x.Item.Name=="塔的钥匙").Status==State.Review,
                "damaged key table is not evidence of absence");
            Check(results.Single(e=>e.Item.Id==5040000).Status==State.Former,"positive reward flag");
            Check(results.Single(e=>e.Item.English=="Longbow").Evidence.Contains("固定地点拾取") &&
                results.Single(e=>e.Item.English=="Longbow").Status==State.Former,"positive pickup flag");
            var shifted=ExampleSlot("同名",20001,true);
            Write(shifted,0x38,BitConverter.ToInt32(shifted,0x38)+1);
            var tentative=new Character{Name="同名",Level=50};
            Reader.ReadSlot(shifted,tentative);
            Check(tentative.Past.Count==0 && tentative.Owned.Count>0,"misaligned events off, inventory still available");
            shifted=ExampleSlot("同名",20001,true);
            shifted[BitConverter.ToInt32(shifted,0x38)+4+5]=0;
            Reader.ReadSlot(shifted,tentative);
            Check(tentative.Past.Count==0,"unconfirmed cycle disables history");
            shifted=ExampleSlot("同名",20001,true);
            int flagStart=BitConverter.ToInt32(shifted,0x38)+4;
            for(int i=100;i<1500;i++) shifted[flagStart+i]=255;
            Reader.ReadSlot(shifted,tentative);
            Check(!tentative.HistoryReadable && tentative.Past.Count==0,"dense invalid event region ignored");
            var worn=ExampleSlot("同名",20001,true);
            int satchel=112+6144*8+104+0x31c;
            int box=satchel+0x8924+4+0x190;
            Write(worn,box+92,0);
            Write(worn,satchel+0x880c+116,unchecked((int)0xb0000000)+372);
            var partial=new Character{Name="同名",Level=50};
            Reader.ReadSlot(worn,partial);
            Check(db.Compare(partial).Single(x=>x.Item.Name=="灵魂箭").Status==State.Review,
                "invisible box index withheld");
            Check(!partial.Owned.ContainsKey(0x40000000+372),"stale shortcut ignored");
            var held=ExampleSlot("同名",20001,false);
            int pack=112+6144*8+0x31c;
            Write(held,pack-4,5);
            Write(held,pack+16,unchecked((int)0xb0000000)+372);
            Write(held,pack+20,0x40000000+372); Write(held,pack+24,3);
            Write(held,pack+32,unchecked((int)0xb0000000)+1300000);
            Write(held,pack+36,0x40000000+1300000); Write(held,pack+40,1);
            Write(held,pack+0x880c,1300000); Write(held,pack+0x8810,-1);
            Write(held,pack+0x880c+116,unchecked((int)0xb0000000)+372);
            var check=new Character{Name="同名",Level=50};
            Reader.ReadSlot(held,check);
            Check(check.Owned[0x40000000+372].Contains("快捷栏") && check.Owned[0x40000000+1300000].Contains("已记忆"),
                "shortcuts and attuned spells with matching inventory");
            Write(held,pack+24,0);
            check=new Character{Name="同名",Level=50};
            Reader.ReadSlot(held,check);
            Check(!check.Owned.ContainsKey(0x40000000+372),"zero quantity not counted");
            Write(held,pack-4,0);
            Fails(()=>Reader.ReadSlot(held,check),"mismatched inventory count");
            Reader.Note(players[0],5040001,"仓库");
            Check(db.Compare(players[0]).Single(x=>x.Item.Id==5040000).Status==State.Held,
                "actual possession outranks a past reward");
            var gestures=results.Where(e=>e.Item.Kind=="肢体动作").ToArray();
            Check(gestures.Length==33 && gestures.Single(x=>x.Status==State.Missing).Item.Name=="郑重道谢","gesture order: proper bow");
            Check(gestures.Single(x=>x.Status==State.Missing).Evidence.Contains("先召唤海泽尔"),"before Abyss Watchers");
            var pending=ExampleSlot("同名",20001,true);
            pending[flagStart+11623]=128;
            var conflicted=new Character{Name="同名",Level=50};
            Reader.ReadSlot(pending,conflicted);
            Check(conflicted.HistoryReadable && conflicted.WatchersDefeated==null &&
                  !db.Compare(conflicted).Single(e=>e.Item.Id==0x60000010).Evidence.Contains("本周目"),
                  "ambiguous boss/lot pair suppresses advice");
            pending[flagStart+86031]=8;
            var late=new Character{Name="同名",Level=50};
            Reader.ReadSlot(pending,late);
            Check(late.WatchersDefeated==true && db.Compare(late).Single(e=>e.Item.Id==0x60000010)
                  .Evidence.Contains("等下周目"),"after Abyss Watchers");
            pending[flagStart+86540]=128; // 50006120, delivered by Greirat
            var gift=new Character{Name="同名",Level=50};
            Reader.ReadSlot(pending,gift);
            Check(db.Compare(gift).Single(x=>x.Item.Name=="蓝泪石戒指").Status==State.Former &&
                  !late.Past.ContainsKey(0x20000000+20180),"quest lot historical evidence limited to matching character");
            var moved=ExampleSlot("同名",20001,true);
            int next=BitConverter.ToInt32(moved,0x40);
            // A self-consistent relocated event directory must still match the
            // independent walk past both inventory tables and variable lists.
            Array.Copy(moved,flagStart-4,moved,flagStart,next-flagStart+4);
            Write(moved,0x38,flagStart);
            Write(moved,0x14,flagStart-0x6c);
            Write(moved,0x40,next+4);
            var relocated=new Character{Name="同名",Level=50};
            Reader.ReadSlot(moved,relocated);
            Check(!relocated.HistoryReadable && relocated.Owned.Count>0 && !relocated.WatchersDefeated.HasValue,
                  "relative event location checked separately from section pointers");
            var broken=new Character();
            Reader.ReadGestures(new byte[164],0,broken);
            Check(db.Compare(broken).Where(x=>x.Item.Kind=="肢体动作").All(x=>x.Status==State.Review),"bad gestures do not report missing");
            Reader.Note(broken,6070099,"背包");
            Check(db.Compare(broken).Where(x=>x.Item.Kind=="武器" && x.Status==State.Review)
                .Select(x=>x.Item.Id).SequenceEqual(new[]{6070000}),"invalid reinforcement affects only its base weapon");
            Reader.Note(broken,6070001,"仓库");
            Check(db.Compare(broken).Single(x=>x.Item.Id==6070000).Status==State.Held,
                "a valid copy still proves ownership");
            var bad=ExampleSlot("同名",20000,false);
            Write(bad,112+6144*8+0x31c+0x8924,Int32.MaxValue);
            Fails(()=>Reader.ReadSlot(bad,players[1]),"overflow in variable table");
            bad=ExampleSlot("同名",20000,false); Write(bad,4,101);
            Fails(()=>Reader.ReadSlot(bad,players[1]),"unknown version");
            Fails(()=>Reader.Read(new byte[64],CancellationToken.None),"truncated container");
            data[9307000]++;
            Fails(()=>Reader.Read(data,CancellationToken.None),"checksum mismatch, including unused data");
            data[9307000]--;
            Write(data,84,Int32.MinValue);
            Fails(()=>Reader.Read(data,CancellationToken.None),"entry name outside archive");
        }
        static partial void Additional()
        {
            SlotTests();
            var db=new Catalog(); var entries=db.Compare(null);
            CheckItemIdentity(db);
            Check(entries.Count==934 && entries.All(x=>x.Status==State.Unknown),"no save, no inferred missing items");
            Check(db.Items.Select(i=>i.Id).Distinct().Count()==934 && db.Items.All(i=>i.Name.IndexOf('#')==-1),"unique playable items");
            var counts=new[]{286,361,116,38,30,38,33,9,23};
            var countsAch=new[]{0,0,107,34,27,35,33,8,0};
            for(int i=0;i<Catalog.Kinds.Length;i++)
            {
                var items=db.Items.Where(x=>x.Kind==Catalog.Kinds[i]);
                Check(items.Count()==counts[i] && items.Count(x=>x.Achievement)==countsAch[i],Catalog.Kinds[i]);
            }
            Check(Rewards.Known.Count==214 && Rewards.Known.All(r=>db.ById.ContainsKey(r.Id)) &&
                Rewards.Known.Select(r=>r.Id).Distinct().Count()==214,"distinct valid reward keys");
            Check(Offering.All.Length==7 && Offering.All.All(o=>
                db.ById[o.Pact].Kind=="誓约" && db.ById[o.Material].Kind==Catalog.Extra &&
                new[]{o.First}.Concat(o.Last).All(id=>Offering.For(id)==o && db.ById[id].Guide.Contains(id==o.First?"10":"30"))),
                "all seven offering tables, including two rewards at 30 swordgrass");
            Check(Offering.For(0x60000010).Material==0x40000175 && Offering.For(0x20004edf)==null,
                "gesture links to tongue, higher wolf ring not confused with offering");
            foreach (int start in new[]{150,190})
            {
                var valid=true;
                for(int variant=0;variant<22;variant++)
                {
                    var c=new Character();
                    Reader.Note(c,0x40000000+start+variant,"背包");
                    valid &= c.Owned.Single().Key==0x40000000+start &&
                        c.Owned.Single().Value.Single()=="背包 +"+variant/2;
                }
                Check(valid,"both flask variants, levels 0..10, base "+start);
            }
            Check(db.Items.Where(x=>x.Kind=="防具").All(x=>x.Set.Length>0),"armor groups");
            Check(new Filter {Query="亚特大剑"}.Apply(entries).Single().Item.Id==6070000,"Chinese aliases");
            Check(new Filter {Query="LIFE RING ＋3",Kind="戒指",Achievement=true,Cycle=3}.Apply(entries).Single().Item.Id==0x20000000+20003,"English and plus level");
            Check(new Filter {Edition=2,Achievement=true}.Apply(entries).Count()==0,"DLC excluded from trophies");
            var f=new Filter {Query="教堂",Zone="幽邃教堂"};
            var sw=Stopwatch.StartNew();
            for(int i=0;i<200;i++) f.Apply(entries).ToList();
            Console.WriteLine("Filter avg {0:N2} ms",sw.Elapsed.TotalMilliseconds/200);
        }
        static void CheckItemIdentity(Catalog db)
        {
            const int mask=0x14a62f80,alternate=0x12656740;
            var c=new Character();
            Reader.Note(c,alternate,"背包");
            Reader.Note(c,alternate,"已装备");
            var found=db.Compare(c).Single(x=>x.Status==State.Held);
            Check(found.Item.Id==mask && found.Item.Name=="小偷面具" &&
                found.Evidence.Contains("已装备") && found.Evidence.Contains("背包"),
                "alternate mask ID resolves to the existing catalog entry");
            Reader.Note(c,mask,"仓库");
            Check(c.Owned.Count==1 && c.Owned[mask].Contains("仓库") &&
                c.SupplyCounts[alternate].Bag==1 && c.SupplyCounts[mask].Box==1,
                "both mask records count once without changing physical IDs");
            var unknown=new Character();
            foreach(int raw in new[]{23990000,0x10000000+99002999,0x20000000+10999,0x20000000+21999,
                0x40000000+1999999,0x40000000+2999999,0x40000000+3799999})
                Reader.Note(unknown,raw,"背包");
            Check(unknown.Owned.Count==7 && db.Compare(unknown).Concat(db.Compare(unknown,true))
                .All(e=>e.Status==State.Missing),"unlisted IDs never contaminate other items or award them");
            var all=new Character();
            foreach(var item in db.ById.Values.Where(i=>i.Kind!="肢体动作"))
                Reader.Note(all,item.Id,"背包");
            var gestures=new byte[41*4];
            for(int i=0;i<41;i++) Write(gestures,i*4,(i<<16)+2*(i+1)+1);
            Reader.ReadGestures(gestures,0,all);
            Check(all.Owned.Count==db.ById.Count && db.Compare(all).Concat(db.Compare(all,true))
                .All(e=>e.Status==State.Held),"every catalog and appendix ID survives decoding as a distinct item");
        }
        static partial void CatalogReport(Character c)
        {
            var db=new Catalog();
            var items=db.Compare(c);
            Console.WriteLine("Collection held {0}/{1}; required held {2}/244; inventory appendix {3}/212",
                items.Count(x=>x.Status==State.Held),items.Count,items.Count(x=>x.Status==State.Held && x.Item.Achievement),
                db.Compare(c,true).Count(x=>x.Status==State.Held));
            Console.WriteLine("Missing gestures: "+String.Join("、",items.Where(x=>x.Item.Kind=="肢体动作" &&
                x.Status==State.Missing).Select(x=>x.Item.Name)));
            Console.WriteLine("Current journey, Abyss Watchers defeated: "+(c.WatchersDefeated?.ToString()??"unconfirmed"));
            foreach(var k in Catalog.Kinds)
            {
                var g=items.Where(x=>x.Item.Kind==k).ToList();
                Console.WriteLine("{0} held {1}/{2} missing {3} review {4} former {5}",k,g.Count(x=>x.Status==State.Held),g.Count,
                    g.Count(x=>x.Status==State.Missing),g.Count(x=>x.Status==State.Review),g.Count(x=>x.Status==State.Former));
            }
            Console.WriteLine("Not held (required): "+String.Join("、",items.Where(x=>x.Item.Achievement &&
                (x.Status==State.Former || x.Status==State.Missing)).Select(x=>x.Item.Name)));
            Console.WriteLine("Special tools not held: "+String.Join("、",items.Where(x=>x.Item.Kind=="特殊道具" &&
                x.Status!=State.Held).Select(x=>x.Item.Name)));
            Console.WriteLine("History evidence: {0} matched presently owned, {1} flags",
                c.Past.Keys.Count(n=>c.Owned.ContainsKey(n)),c.Past.Count);
            Console.WriteLine("Unlisted item IDs: "+String.Join(" ",c.Owned.Keys.Where(n=>!db.ById.ContainsKey(n))
                .OrderBy(n=>n).Select(n=>n.ToString("X8"))));
        }
    }
}
