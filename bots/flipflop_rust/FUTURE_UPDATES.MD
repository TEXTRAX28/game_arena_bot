Use idle cores 



(.venv) PS C:\Users\natan\game_arena\bots\flipflop_rust> python bot.py 5x5         
[FlipFlopRustBot] side=white board: aaaaa/ooooo/ooooo/ooooo/xxxxx
[FlipFlopRustBot] white: C1->C5 value=220 depth=10 nodes=2241536 tt_hits=318834
[FlipFlopRustBot] enemy moved: B5 -> C5
[FlipFlopRustBot] side=white board: aobaa/ooooo/ooooo/ooooo/xxoxx
[FlipFlopRustBot] white: D1->D4 value=1440 depth=9 nodes=2044928 tt_hits=298435
[FlipFlopRustBot] enemy moved: C5 -> B4
[FlipFlopRustBot] side=white board: aooaa/oaoyo/ooooo/ooooo/xxoox
[FlipFlopRustBot] white: B1->B3 value=1600 depth=9 nodes=2103296 tt_hits=247790
[FlipFlopRustBot] enemy moved: B4 -> A4
[FlipFlopRustBot] side=white board: aooaa/booyo/oyooo/ooooo/xooox
[FlipFlopRustBot] white: E1->E3 value=1895 depth=10 nodes=3699712 tt_hits=587578
[FlipFlopRustBot] enemy moved: A4 -> B5
[FlipFlopRustBot] side=white board: aaoaa/oooyo/oyooy/ooooo/xoooo
[FlipFlopRustBot] white: A1->A4 value=1930 depth=10 nodes=3900416 tt_hits=565272
[FlipFlopRustBot] enemy moved: B5 -> B4
[FlipFlopRustBot] side=white board: aooaa/yboyo/oyooy/ooooo/ooooo
[FlipFlopRustBot] white: B3->C4 value=1605 depth=12 nodes=3648512 tt_hits=780001
[FlipFlopRustBot] enemy moved: B4 -> C3
[FlipFlopRustBot] side=white board: aooaa/yoxyo/ooaoy/ooooo/ooooo
[FlipFlopRustBot] white: A4->B5 value=99989 depth=12 nodes=501524 tt_hits=98603
[FlipFlopRustBot] enemy moved: A5 -> A3
[FlipFlopRustBot] side=white board: oxoaa/ooxyo/boaoy/ooooo/ooooo
[FlipFlopRustBot] white: B5->B4 value=99991 depth=9 nodes=20178 tt_hits=3463
[FlipFlopRustBot] enemy moved: A3 -> C1
[FlipFlopRustBot] side=white board: oooaa/oyxyo/ooaoy/ooooo/ooaoo
[FlipFlopRustBot] white: E3->C1 value=0 depth=0 nodes=1 tt_hits=0
[FlipFlopRustBot] enemy moved: E5 -> E3
[FlipFlopRustBot] side=white board: oooao/oyxyo/ooaob/ooooo/ooxoo
[FlipFlopRustBot] white: C4->C5 value=99995 depth=5 nodes=357 tt_hits=91
[FlipFlopRustBot] enemy moved: D5 -> C5
[FlipFlopRustBot] side=white board: ooboo/oyoyo/ooaob/ooooo/ooxoo
[FlipFlopRustBot] white: B4->C5 value=99997 depth=3 nodes=85 tt_hits=12
[FlipFlopRustBot] enemy moved: C3 -> C5
[FlipFlopRustBot] side=white board: ooboo/oooyo/oooob/ooooo/ooxoo
[FlipFlopRustBot] white: C1->C5 value=99999 depth=1 nodes=14 tt_hits=0


why it almost threw my game away? when E3 -> C1 it only search on 1 node. Why?