"""Continuous mixed Gomoku training shared by local, CUDA, and remote training."""
from copy import deepcopy
from pathlib import Path
from collections import defaultdict
import hashlib
import json
import math
import os
import time

import numpy as np
import torch

import az
import training_profile
import training_rating as rating
import training_selfplay as sp
import training_update as upd
from rules import Position, five_windows
from training_resume import pack_replay, unpack_replay, save_session

SEED_HASH = '6814163114b788181fac6af826475cbc9083ecf24e94b2895e473f6fd3ebd5dc'
QUOTA = {9: 45, 10: 6, 11: 8, 12: 10, 13: 14, 14: 22, 15: 195}
RUN_SEED = 2026121701


def budget(game):
    depth = len(game.moves)
    if depth < 6:
        return 64
    board = np.asarray(game.position.board, dtype=np.int8)
    lines = board[five_windows(game.size)]
    sums = lines.sum(1)
    if np.any(abs(sums) == 4):
        return 64
    if np.any((abs(sums) == 3) & ((lines == 0).sum(1) == 2)):
        return 256
    return 128 if game.size >= 13 else 96


def starts(size, count, seed):
    return rating.heldout_openings(size, count, seed=seed)


def position(n, moves):
    pos = Position(board=(0,) * (n*n))
    for p in moves:
        pos = pos.play(int(p))
    return pos


def family(n, moves):
    return min((tuple(sorted(a[::2])), tuple(sorted(a[1::2])))
               for a in rating._opening_family(moves, n))


def openings(seed, pairs, blocked):
    # Pre-allocate disjoint families, including color-preserving move reorderings.
    result = []
    for n, count in [(9, pairs*2//5), (15, pairs-pairs*2//5)]:
        for moves in starts(n, count+100, seed):
            key = (n, family(n, moves))
            if key in blocked:
                continue
            blocked.add(key)
            result.append((n, moves))
            count -= 1
            if not count:
                break
        if count:
            raise ValueError('独立开局不足')
    return result


def protocol():
    blocked = set()
    checks = {i: openings(11000+i, 50, blocked) for i in range(5,101,5)}
    confirm = {i: openings(12000+i, 50, blocked) for i in checks}
    monitor = openings(13000, 100, blocked)
    blind = openings(14000, 250, blocked)
    return checks, confirm, monitor, blind, blocked


def schedule(net, rng, index, blocked):
    plan = sp.plan_round(rng,index,300,40)
    for part, counts in [(plan[:300], QUOTA), (plan[300:], {9:7,10:1,11:1,12:2,13:2,14:3,15:24})]:
        sizes = [n for n,c in counts.items() for _ in range(c)]
        rng.shuffle(sizes)
        for task,n in zip(part,sizes,strict=True):
            task['size'] = n
    # Rank opening candidates by absolute root value instead of assuming random = fair.
    tasks = [t for t in plan if t['size']==15]
    pool = [m for m in starts(15,320,21000+index) if (15,family(15,m)) not in blocked]
    roots = az.searches(net,[position(15,m) for m in pool],32)
    order = np.argsort([abs(r.value) for r in roots])
    rng.shuffle(tasks)
    for task,j in zip(tasks[:90],order[:90],strict=True):
        task['opening'] = pool[j]
    return plan


def split_games(games, rng):
    groups = defaultdict(list)
    for g in games:
        groups[g.size].append(g)
    fit, val, branches = defaultdict(list),defaultdict(list),defaultdict(list)
    for n,group in groups.items():
        rng.shuffle(group)
        for i,g in enumerate(group):
            dest = val if i < max(1,round(len(group)*.1)) else fit
            dest[n].extend((x,p,float(g.position.result*turn)) for x,p,turn in g.history)
            if dest is fit:
                branches[n].extend((x,p,float(z)) for x,p,z,_,_ in g.side_history)
    return dict(fit), dict(val), dict(branches)


def review(net, fit, rng, visits=512):
    # Re-search high-surprise positions without opening noise. Keep the actual outcome.
    rows = []
    device = next(net.parameters()).device
    with torch.inference_mode():
        for n,items in fit.items():
            for start in range(0,len(items),128):
                batch = items[start:start+128]
                x,p,z = (torch.as_tensor(np.stack(a),device=device,dtype=torch.float32)
                         for a in zip(*batch))
                logits,v = net(x)
                kl = (p*(p.clamp_min(1e-9).log()-logits.reshape_as(p).log_softmax(1))).sum(1)
                surprise = (kl + .5*(v.flatten()-z).abs()).cpu().tolist()
                rows.extend((score,n,item) for score,item in zip(surprise,batch)
                            if item[0][:2].sum() >= 8)
    rows.sort(key=lambda r:r[0],reverse=True)
    chosen, seen = [],set()
    for _,n,item in rows:
        x,p,z = item
        key = (n,x.tobytes())
        if key in seen:
            continue
        seen.add(key)
        turn = 1 if x[2,0,0] else -1
        board = tuple(map(int,((x[0]-x[1])*turn).flatten()))
        chosen.append((Position(board=board,turn=turn),item))
        if len(chosen)==128:
            break
    result = defaultdict(list)
    if chosen:
        roots = az.searches(net,[pos for pos,_ in chosen],visits)
        for (pos,(x,p,z)),root in zip(chosen,roots):
            target = root.visit_policy(pos.size**2)
            p[:] = target
            result[pos.size].append((x,target,z))
    return dict(result)


def mix(fit, history, hard, branches, rng):
    out = {n:list(items) for n,items in fit.items()}
    count = sum(map(len,fit.values()))
    def sample(buckets, share):
        pool = [(n,item) for bucket in buckets for n,items in bucket.items() for item in items]
        for i in rng.choice(len(pool),min(len(pool),round(count*share)),replace=False):
            n,item = pool[i]
            out.setdefault(n,[]).append(item)
    sample(history[-5:],.5)
    sample(history[:-5],.2)
    sample(hard,.25)
    sample(branches,.1)
    return out


def optimizer_for(net):
    groups = [[p for name,p in net.named_parameters() if name.startswith('body.')==body]
              for body in (False,True)]
    return torch.optim.AdamW([{'params':g,'lr':lr} for g,lr in zip(groups,(5e-5,5e-6))])


def snapshot(net,ema,opt):
    return deepcopy((net.state_dict(),ema.state_dict(),opt.state_dict()))


def restore(net,ema,opt,snap):
    net.load_state_dict(snap[0])
    ema.load_state_dict(snap[1])
    opt.load_state_dict(deepcopy(snap[2]))


def learn(net,ema,opt,data,val,rng,limit=10,*,losses=None,check=lambda: None,notify=None):
    best = None
    epochs = []
    for ep in range(1,limit+1):
        check()
        net.train()
        for module in net.modules():
            if isinstance(module,torch.nn.BatchNorm2d):
                module.eval()
        def average(index,total,*_):
            with torch.no_grad():
                for a,b in zip(ema.parameters(),net.parameters(),strict=True):
                    a.lerp_(b,.001)
            if notify:
                notify(epoch=ep,batch=index,batches=total)
        batches = upd.make_batches(data,rng,batch_size=128)
        p,v = upd.train_batches(net,opt,batches,rng,on_batch=average,stats={},value_weight=.5)
        loss,_ = upd.validation_loss(net.eval(),val,value_weight=.5)
        if not math.isfinite(loss):
            raise ValueError('验证损失无效')
        if losses is not None:
            count=sum(map(len,data.values()))
            losses.append((float(p/count),float(v/count)))
        epochs.append([ep,(p+.5*v)/sum(map(len,data.values())),loss])
        if best is None or loss < best[0]:
            best = loss,ep,snapshot(net,ema,opt)
        if notify:
            notify(epochHistory=[list(e) for e in epochs],selected=best[1])
        if ep>=4 and ep-best[1]>=2:
            break
    restore(net,ema,opt,best[2])
    return epochs,best[1]


def match(a,b,pairs,visits=64,*,check=lambda: None,progress=None):
    games=[]
    for i in range(0,len(pairs),12):
        check()
        block = rating.mixed_games(a,b,pairs[i:i+12],lambda n:visits,None)
        for g in block:
            g['opening']+=i
        games.extend(block)
        if progress:
            progress(rating._wdl(games))
    return games


def summary(games):
    wdl=rating._wdl(games)
    points=np.array([rating.score_rate(wdl[i:i+2]) for i in range(0,len(wdl),2)])
    boots=np.random.default_rng(4701).choice(points,(5000,len(points))).mean(1)
    lo,hi=np.quantile(boots,[.025,.975])
    return dict(score=rating.score_rate(wdl),low=float(lo),high=float(hi),
                wins=wdl.count('W'),draws=wdl.count('D'),losses=wdl.count('L'),
                bySize={str(n):rating.score_rate(rating._wdl([g for g in games if g['size']==n]))
                        for n in (9,15)},wdl=wdl)


def save_model(p,model,template,step,counts):
    save_session(p,dict(template,round=step,weights={k:t.cpu() for k,t in model.state_dict().items()},
                        gamesBySize={str(n):c for n,c in counts.items()}))

def run(seed,out):
    if not (Path('/content').is_dir() and os.environ.get('COLAB_RELEASE_TAG')):
        raise RuntimeError('仅在 Google Colab 远程运行时训练')
    if not torch.cuda.is_available():
        raise RuntimeError('Colab 未分配 GPU，已停止')
    if hashlib.sha256(seed.read_bytes()).hexdigest()!=SEED_HASH:
        raise ValueError('不是已验证的 1750 起点')
    print('Colab GPU',torch.cuda.get_device_name(0),'FP32',flush=True)
    torch.set_num_threads(1)
    run_session(seed,out,device='cuda',log=print)


def run_session(seed,out,*,device,rounds=100,simulation_visits=None,cancel=None,publish=None,
                stage=lambda *args: None,completed=None,notify=None,log=None):
    if (type(rounds) is not int or rounds < training_profile.CONTINUOUS_ROUNDS_MIN
            or rounds % training_profile.CONTINUOUS_ROUNDS_STEP):
        raise ValueError(
            f"连续混训轮数须为 {training_profile.CONTINUOUS_ROUNDS_STEP} 的倍数"
            f"（至少 {training_profile.CONTINUOUS_ROUNDS_MIN} 轮）")
    if simulation_visits is not None and (
            type(simulation_visits) is not int or not 1 <= simulation_visits <= 512):
        raise ValueError('快速模拟搜索次数无效')
    def compare(kind,a,b,pairs,prev=""):
        def progress(wdl):
            if notify:
                notify(contest=kind,results=prev+wdl,totalGames=len(prev)+2*len(pairs))
        progress("")
        return match(a,b,pairs,check=check,progress=progress)

    def check():
        if cancel is not None and cancel.is_set():
            raise InterruptedError('训练已停止')

    base=hashlib.sha256(seed.read_bytes()).hexdigest()
    torch.manual_seed(RUN_SEED)
    rng=np.random.default_rng(RUN_SEED)
    out.mkdir(exist_ok=True,parents=True)
    template=torch.load(seed,map_location='cpu',weights_only=True)
    if completed is not None:
        from training_profile import CONTINUOUS_ID
        template['profileId']=CONTINUOUS_ID
    baseline=az.load_net(seed,device)[0].eval().requires_grad_(False)
    champ,ema,net=[deepcopy(baseline) for _ in range(3)]
    net.requires_grad_(True)
    opt=optimizer_for(net)
    checks,confirm,monitor,blind,blocked=protocol()
    path=out/'continuous.pt'
    logs,history,hard,branches=[],[],[],[]
    current=0
    scale=1.
    stale=0
    peak=.5
    safe=snapshot(net,ema,opt)
    if path.exists():
        state=torch.load(path,map_location='cpu',weights_only=True)
        if state['base']!=base or state['version']!=1:
            raise ValueError('断点不匹配')
        restore(net,ema,opt,state['learner'])
        champ.load_state_dict(state['champ'])
        safe=state['safe']
        logs,current,scale,stale,peak=[state[k] for k in ('logs','current','scale','stale','peak')]
        rng.bit_generator.state=state['rng']
        for buf,key in [(history,'history'),(hard,'hard'),(branches,'branches')]:
            buf.extend(unpack_replay(s) for s in state[key])
        del state
    with az.rating_graphs(torch.device(device).type=='cuda'):
        for index in range(len(logs)+1,rounds+1):
            check()
            stage(index,'openings')
            start=time.monotonic()
            teacher=champ if index%4==0 else ema
            plan=schedule(teacher,rng,index,blocked)
            stage(index,'selfplay')
            split=[]
            if log:
                log('第',index,'轮，自对弈')
            result=sp.play_round(teacher,plan,rng,cancel,publish,target_games=sum(QUOTA.values()),
                                 simulation_visits=simulation_visits,
                                 budget=None if simulation_visits is not None else budget,
                                 collect_games=lambda gs:split.extend(split_games(gs,rng)))
            check()
            if result['gamesBySize']!=QUOTA:
                raise ValueError('对局配额不匹配')
            fit,val,side=split
            stage(index,'samples')
            if notify:
                notify(fit=sum(map(len,fit.values())),validation=sum(map(len,val.values())),
                       side=sum(map(len,side.values())),historyRounds=len(history),
                       historySize=sum(len(v) for bucket in history for v in bucket.values()),
                       outcomes=[result['health'][k] for k in ('blackWins','draws','whiteWins')])
            stage(index,'review')
            difficult=review(teacher,fit,rng)
            stage(index,'mix')
            hard=(hard+[difficult])[-20:]
            branches=(branches+[side])[-20:]
            data=mix(fit,history,hard,branches,rng)
            history=(history+[fit])[-20:]
            lr=max(5e-6,5e-5*min(1.,index/5)*scale)
            for group,rate in zip(opt.param_groups,(lr,lr*.1)):
                group['lr']=rate
            if notify:
                notify(reviewed=sum(map(len,difficult.values())),train=sum(map(len,data.values())),
                       lr=lr,scale=scale,stale=stale,peak=peak)
            stage(index,'update')
            losses=[]
            epochs,chosen=learn(net,ema,opt,data,val,rng,losses=losses,check=check,notify=notify)
            check()
            row=dict(round=index,lr=lr,policy=losses[chosen-1][0],value=losses[chosen-1][1],
                     samples=sum(len(items) for split_set in split for items in split_set.values()),
                     epochs=epochs,selected=chosen,
                     train=sum(map(len,data.values())),validation=sum(map(len,val.values())),
                     reviewed=sum(map(len,difficult.values())),source='champion' if teacher is champ else 'ema')
            if index%5==0:
                if log:
                    log('第',index,'轮，换色评测')
                stage(index,'evaluate')
                gate=compare('gate',ema,champ,checks[index])
                if summary(gate)['score']>=.52:
                    gate+=compare('confirm',ema,champ,confirm[index],rating._wdl(gate))
                row['gate']=summary(gate)
                if notify:
                    notify(gateResult=row['gate'])
                row['baseline']=summary(compare('baseline',ema,baseline,monitor))
                score=row['baseline']['score']
                if len(gate)==200 and row['gate']['low']>.5 and score>=peak-.03:
                    champ.load_state_dict(ema.state_dict())
                    current=index
                    safe=snapshot(net,ema,opt)
                if score>peak+.005:
                    peak,stale=score,0
                else:
                    stale+=1
                if stale>=3:
                    scale=max(.1,scale*.5)
                    stale=0
                prev=[r['baseline'] for r in logs if 'baseline' in r]
                if prev and max(row['baseline']['high'],prev[-1]['high'])<peak-.05:
                    restore(net,ema,opt,safe)
                    scale=max(.1,scale*.5)
                    row['rollback']=True
            if notify:
                notify(scale=scale,stale=stale,peak=peak)
            stage(index,'save')
            row.update(champion=current,seconds=round(time.monotonic()-start,2))
            logs.append(row)
            state=dict(version=1,base=base,logs=logs,current=current,scale=scale,peak=peak,stale=stale,
                       learner=snapshot(net,ema,opt),champ=champ.state_dict(),safe=safe,rng=rng.bit_generator.state,
                       history=list(map(pack_replay,history)),hard=list(map(pack_replay,hard)),
                       branches=list(map(pack_replay,branches)))
            save_session(path,state)
            del state
            (out/'metrics.json').write_text(json.dumps(logs,ensure_ascii=False),encoding='utf8')
            if current==index:
                save_model(out/f'champion-{index:03d}.pt',champ,template,index,
                           {n:v*index for n,v in QUOTA.items()})
            if completed is not None:
                completed(row,ema,template)
            elif log:
                log(json.dumps(row,ensure_ascii=False))
            if (out/'PAUSE').exists():
                return
        if rounds==100 and not (out/'blind.json').exists():
            stage(100,'blind')
            final=compare('blind',champ,baseline,blind)
            record=dict(champion=current,summary=summary(final),games=final,openings=blind)
            (out/'blind.json').write_text(json.dumps(record),encoding='utf8')
            if notify:
                notify(blindResult=record['summary'])
                stage(100,'complete')
            if log:
                log('500 局盲测',record['summary'])


if __name__=='__main__':
    folder=Path(__file__).resolve().parent
    run(folder/'start.pt',folder/'results')
