CSS = """
<style>
:root { --sun: #F2994A; --rose: #EB5757; --ink: #1f2430; --muted: #8a8f9c; --card: rgba(255,255,255,0.04); }
.block-container { padding-top: 3.4rem; max-width: 1400px; }
.hero {
  padding: 1.4rem 1.6rem; border-radius: 18px; margin-bottom: 1rem; color: #fff;
  background: linear-gradient(120deg, #F2994A 0%, #EB5757 55%, #9B51E0 100%);
  box-shadow: 0 10px 30px rgba(235, 87, 87, 0.25);
}
.hero h1 { margin: 0; font-size: 2.0rem; line-height: 1.2; color: #fff; }
.hero p { margin: .35rem 0 0; opacity: .95; font-size: 1.0rem; }
.chips { display: flex; flex-wrap: wrap; gap: .4rem; margin: .4rem 0 .2rem; }
.chip {
  display: inline-block; padding: .18rem .6rem; border-radius: 999px; font-size: .80rem;
  background: rgba(242,153,74,.14); color: inherit; border: 1px solid rgba(242,153,74,.35); white-space: nowrap;
}
.chip.good { background: rgba(39,174,96,.12); border-color: rgba(39,174,96,.4); }
.chip.warn { background: rgba(235,87,87,.12); border-color: rgba(235,87,87,.4); }
.wx { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: .5rem; margin: .6rem 0 1rem; }
.wx > div { border: 1px solid rgba(128,128,128,.25); border-radius: 12px; padding: .55rem .7rem; font-size: .85rem; }
.wx b { font-size: 1.05rem; }
.tl { position: relative; margin-left: .6rem; padding-left: 1.4rem; border-left: 2px dashed rgba(242,153,74,.55); }
.stop { position: relative; margin: 0 0 .9rem; padding: .9rem 1rem; border-radius: 14px;
  border: 1px solid rgba(128,128,128,.25); background: var(--card); }
.stop:before { content: attr(data-n); position: absolute; left: -2.35rem; top: .9rem; width: 1.7rem; height: 1.7rem;
  border-radius: 50%; background: var(--sun); color: #fff; font-weight: 700; font-size: .85rem;
  display: flex; align-items: center; justify-content: center; box-shadow: 0 0 0 4px rgba(242,153,74,.18); }
.stop.generic:before { background: #9ca3af; }
.stop .time { font-weight: 700; color: var(--sun); font-size: .9rem; }
.stop .title { font-weight: 700; font-size: 1.08rem; margin: .1rem 0; }
.stop .title a { text-decoration: none; }
.stop .desc { margin: .35rem 0; }
.why { margin-top: .5rem; padding: .5rem .7rem; border-radius: 10px; background: rgba(155,81,224,.10);
  border-left: 3px solid #9B51E0; font-size: .92rem; }
.wiki { display: flex; gap: .7rem; margin-top: .55rem; font-size: .85rem; color: var(--muted); }
.wiki img { width: 72px; height: 72px; object-fit: cover; border-radius: 10px; flex-shrink: 0; }
.leg { margin: -.4rem 0 .5rem -.2rem; font-size: .82rem; color: var(--muted); }
.panel { border: 1px solid rgba(128,128,128,.25); border-radius: 14px; padding: .8rem 1rem; height: 100%; }
.panel h4 { margin: 0 0 .4rem; }
.grp { width: 100%; border-collapse: collapse; font-size: .9rem; margin-bottom: .5rem; }
.grp th, .grp td { text-align: left; padding: .3rem .5rem; border-bottom: 1px solid rgba(128,128,128,.2); }
.trace-line { font-size: .86rem; margin: .12rem 0; }
.bars { margin: .2rem 0 .8rem; }
.bar-row { display: grid; grid-template-columns: minmax(0, 1.3fr) 2fr auto; gap: .5rem; align-items: center; margin: .3rem 0; font-size: .85rem; }
.bar-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar-track { background: rgba(128,128,128,.15); border-radius: 6px; height: 12px; overflow: hidden; }
.bar { height: 100%; border-radius: 6px; background: linear-gradient(90deg, #F2994A, #EB5757); }
.bar.travel { background: linear-gradient(90deg, #56CCF2, #2F80ED); }
.bar-val { font-variant-numeric: tabular-nums; opacity: .85; }
.empty { text-align: center; padding: 2.2rem 1rem; border: 2px dashed rgba(128,128,128,.3); border-radius: 18px; color: var(--muted); }
.empty .big { font-size: 2.6rem; }
</style>
"""
