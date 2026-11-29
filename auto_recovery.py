"""Pure quota classification and conservative credit-recovery scheduling."""
import json
import math


def quota_error(value):
    if isinstance(value,(dict,list)):value=json.dumps(value,ensure_ascii=False)
    text=str(value or '').lower()
    return any(word in text for word in ('usagelimitexceeded','usage_limit','usage limit','rate_limit_exceeded',
        'ratelimitexceeded','rate limit reached','rate limit exceeded','insufficient_quota','quota exceeded',
        'out of credits','credits depleted','credit balance exhausted','利用上限','利用枠の上限','クレジット不足','クレジットが不足'))


def relevant_windows(snapshot,model='',limit_id=''):
    rows=snapshot.get('windows') or []
    hints=[part for part in model.lower().split('-') if part.isalpha() and part not in ('gpt','medium','high')]
    specific=[row for row in rows if row.get('bucket')!='codex' and
              (row.get('bucket')==limit_id or any(part in (str(row.get('bucket',''))+' '+str(row.get('label',''))).lower() for part in hints))]
    if specific:return [row for row in rows if row.get('bucket')=='codex' or row in specific]
    # If a model bucket cannot be identified, do not assume another exhausted bucket is irrelevant.
    return rows


def plan(snapshot,now,fresh_after,not_before,model='',limit_id='',reset_at=None):
    """Pin the five-hour deadline, then require a new account read before resuming.

    Extra purchased credits are independent of subscription-window availability.
    Early/manual top-ups deliberately do not advance the saved deadline.
    """
    valid_time=lambda t:isinstance(t,(int,float)) and not isinstance(t,bool) and math.isfinite(t)
    if valid_time(reset_at) and now<max(reset_at+30,not_before):
        return dict(action='wait',next_check=max(reset_at+30,not_before),reset_at=reset_at,message='5時間枠の回復予定時刻まで待機（手動回復時は手動再開）')
    if not snapshot or isinstance(snapshot.get('fetched_at'),bool) or not isinstance(snapshot.get('fetched_at'),(int,float)) or not math.isfinite(snapshot['fetched_at']) or snapshot['fetched_at']<fresh_after:
        return dict(action='refresh',next_check=now+60,message='利用枠を確認中')
    rows=relevant_windows(snapshot,model,limit_id)
    five_hour=[row for row in rows if row.get('minutes')==300]
    resets=[row.get('resets_at') for row in five_hour]
    if reset_at is None:
        if not resets or not all(valid_time(t) for t in resets):
            return dict(action='refresh',next_check=now+60,message='5時間枠の回復予定時刻を取得中')
        deadline=max(resets)
        if deadline+30>now:
            return dict(action='wait',next_check=max(deadline+30,not_before),reset_at=deadline,message='5時間枠の回復予定時刻まで待機（手動回復時は手動再開）')
        # This metadata read already took place after the deadline.
    if not rows:return dict(action='refresh',next_check=now+60,message='利用枠を取得できないため待機')
    exhausted=[]
    for row in rows:
        remaining=row.get('remaining_percent')
        if isinstance(remaining,bool) or not isinstance(remaining,(int,float)) or not math.isfinite(remaining):
            return dict(action='refresh',next_check=now+60,message='有効な残量を取得できないため待機')
        if remaining<=0:exhausted.append(row)
    if exhausted:
        if all(row.get('minutes')==300 for row in exhausted) and resets and all(valid_time(t) for t in resets) and max(resets)+30>now:
            return dict(action='wait',next_check=max(max(resets)+30,not_before),reset_at=max(resets),message='5時間枠の次の回復予定時刻まで待機')
        return dict(action='blocked',next_check=now,message='回復予定時刻後も利用枠が不足しています。残量を確認して手動で再開してください')
    if now<not_before:return dict(action='wait',next_check=not_before,message='再試行の待機中')
    return dict(action='resume',next_check=now,message='利用枠の回復を確認。再開します')
