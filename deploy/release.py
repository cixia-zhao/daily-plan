"""精确版本发布：沿用锁定依赖、先验备份副本、原子切换与只读验收。"""
import argparse
import base64
from datetime import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT=Path('/opt/daily-plan')
DB=Path('/var/lib/daily-plan/daily_plan.db')
BACKUPS=Path('/var/backups/daily-plan')
ENV=Path('/etc/daily-plan/daily-plan.env')


def run(args,**kwargs):
    return subprocess.run(args,check=True,text=True,**kwargs)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def backup(destination):
    with sqlite3.connect(f'file:{DB}?mode=ro',uri=True) as source,sqlite3.connect(destination) as target:
        source.backup(target)


def verify_http(release):
    import httpx
    from dotenv import dotenv_values
    from itsdangerous import TimestampSigner
    env=dotenv_values(ENV)
    secret=env.get('APP_SESSION_SECRET')
    assert secret,'缺少会话配置'
    session=TimestampSigner(secret).sign(base64.b64encode(json.dumps({'authenticated':True}).encode())).decode()
    with httpx.Client(base_url='http://127.0.0.1:8000',timeout=10,trust_env=False,headers={'Cookie':'daily_plan_session='+session}) as client:
        health=None
        for attempt in range(30):
            try:
                health=client.get('/api/system/health')
                if health.status_code==200:break
            except httpx.TransportError:pass
            time.sleep(.5)
        assert health is not None and health.status_code==200,'健康接口或会话验收失败'
        data=health.json()
        assert data['mode']=='production' and Path(data['database_path']).resolve()==DB
        home = client.get('/')
        assert home.status_code in (200,303)
        for path in ['/?view=plan','/execute','/review','/settings','/gpt-workbench','/more']:
            response=client.get(path);assert response.status_code==200,path
            assert 'UI 预览' not in response.text
        static_files = sorted(path.relative_to(release/'app/static').as_posix() for path in (release/'app/static').rglob('*') if path.is_file() and path.suffix in ('.css','.js','.png','.svg','.ico','.html'))
        for filename in static_files:
            response=client.get('/static/'+filename)
            assert response.status_code==200
            assert hashlib.sha256(response.content).hexdigest()==sha(release/'app/static'/filename),filename
        response=client.get('/execute?date=2026-10-22')
        assert response.status_code==200 and 'data-page="execution-history"' in response.text
        assert 'id="calendar-modal"' not in response.text
        today=client.get('/?view=plan').text
        assert 'id="plan-jump-today"' in today and 'id="plan-date-button"' in today
        review=client.get('/review').text
        assert 'id="calendar-modal"' not in review and 'id="review-week-steps"' in review
        destination=client.get('/return-today')
        assert destination.status_code==303 and destination.headers['cache-control']=='no-store'
        from urllib.parse import parse_qs, urlsplit
        from zoneinfo import ZoneInfo
        current_day=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
        location=urlsplit(destination.headers['location'])
        assert location.path in ('/','/execute','/review')
        assert parse_qs(location.query)['date']==[current_day]
        with sqlite3.connect(f'file:{DB}?mode=ro',uri=True) as database:
            running=database.execute('SELECT 1 FROM task_execution_segments WHERE plan_date=? AND ended_at IS NULL LIMIT 1',(current_day,)).fetchone()
        if location.path=='/execute':
            assert home.status_code==303 and home.headers['location']==destination.headers['location']
        else:
            assert home.status_code==200 and 'id="plan-date-button"' in home.text
        if running:assert location.path=='/execute','正在计时必须回执行页'
        if location.path=='/review':assert parse_qs(location.query)['scope']==['daily']
        assert 'surfaces.css' in today
        assert 'plan-list-surface' in today and '修改目标时长' in today and 'cancel-target-edit' in today
        assert 'target-edit-error' in today
        assert 'id="plan-section" class="panel' not in today
        assert 'execution-controls' in client.get('/execute').text
        assert 'execution-controls' in client.get('/review').text
        assert 'execution-controls' not in client.get('/settings').text
        daily=client.get('/api/daily-review/2026-10-22')
        assert daily.status_code==200 and 'comparison' in daily.json()
        weekly=client.get('/api/weekly-review?anchor_date=2026-10-22')
        assert weekly.status_code==200 and 'previous_days' in weekly.json()['comparison']
        settings=client.get('/api/settings').json()
        assert isinstance(settings['main_project_categories'],list)
        assert 'show_energy_selector' in settings and 'show_day_type_selector' in settings
        assert isinstance(settings.get('category_catalog'),dict) and 'math' in settings['category_catalog']
        notifications=client.get('/api/notifications/status').json()
        assert notifications['configured'] and not notifications['preview']
        assert notifications['channel'] in ('ntfy','wecom','pushplus')
        timer_checks=client.get('/api/timer-checks')
        assert timer_checks.status_code==200 and timer_checks.headers['cache-control']=='no-store'
        assert isinstance(timer_checks.json()['items'],list)
        assert all('id="timer-check-dialog"' in client.get(path).text for path in ('/?view=plan','/execute','/review'))
        paths=client.get('/openapi.json').json()['paths']
        assert '/api/hub/schedule' in paths and '/api/hub/import' in paths
        hub_schedule=client.get('/api/hub/schedule')
        assert hub_schedule.status_code==200 and hub_schedule.headers['cache-control']=='no-store'
        schedule=hub_schedule.json()
        assert schedule['date']==current_day and isinstance(schedule['items'],list)
        if Path('/etc/systemd/system/daily-plan.service.d/plan-hub.conf').is_file():
            with httpx.Client(timeout=3,trust_env=False) as loopback:
                upstream=loopback.get('http://127.0.0.1:8012/api/daily-schedule',params={'date':current_day})
                upstream.raise_for_status()
            fields=('hub_item_id','hub_block_id','title','goal','bucket','scheduled_date','slot','slot_label','done')
            assert [tuple(item[key] for key in fields) for item in schedule['items']]==[
                tuple(item[key] for key in fields) for item in upstream.json()['items']
            ],'今日航线与 Hub 当日排程不一致'
        transfer=client.get('/execute',params={
            'from_hub':1,'hub_item_id':1,'hub_block_id':1,'title':'Hub release check',
            'bucket':'A','scheduled_date':current_day,'slot':1,
        })
        assert transfer.status_code==200 and 'id="hub-execution-item"' in transfer.text and 'Hub release check' in transfer.text
        assert '/api/daily-execution/{plan_date}/quick-corrections' in paths
        assert '/api/daily-execution/{plan_date}/auto-stop' in paths
        assert 'auto-stop-dialog' in client.get('/execute').text
        assert 'execution-records-page' in client.get('/execute').text
        execution=client.get('/execute').text
        assert 'id="plan-date-button"' in execution and 'id="calendar-modal"' in execution
        assert 'id="goal-check"' in execution and 'id="plan-back"' in today
        assert 'id="routine-week"' in review and 'id="routine-daily"' in review
        assert '/api/daily-plans/{plan_date}/goals' in paths
        routines=client.get('/api/routines')
        assert routines.status_code==200 and isinstance(routines.json()['items'],list)
        assert 'today.js' in today and 'execution.js' in execution
        assert 'settings.js' in client.get('/settings').text
        assert 'workbench.js' in client.get('/gpt-workbench').text
        assert 'ui-controls.css' in execution and 'time-correction-add' in execution
        assert 'time-correction-manage' in execution and '返回上一页' in execution
        assert 'network-recovery.js' in execution and 'time-correction.js' in execution
        panel_match=re.search(r'<section[^>]*id="execute-current-panel"[^>]*>.*?</section>',execution,re.S)
        assert panel_match is not None,'未找到当前执行计时面板'
        current_card=panel_match.group(0)
        assert 'id="execute-goal-track"' in current_card and 'class="execution-goal-border"' in current_card
        assert 'id="execute-goal-fill" pathLength="100"' in current_card
        assert 'class="execution-goal-track"' not in execution
        assert 'is-unpinned' in (release/'app/static/surfaces.css').read_text()
        assert '/api/daily-execution/{plan_date}/time-corrections' in paths
        assert '/api/correction-shortcuts' in paths
        current_execution=client.get('/api/daily-execution/'+current_day)
        assert current_execution.status_code==200
        current_data=current_execution.json()
        assert isinstance(current_data['correction_activities'],list)
        assert isinstance(current_data['correction_shortcuts'],list)
        with sqlite3.connect(f'file:{DB}?mode=ro',uri=True) as database:
            correction_columns={row[1] for row in database.execute('PRAGMA table_info(execution_quick_corrections)')}
            assert {'request_json','original_state_json'}<=correction_columns
        assert 'rel="manifest"' in today and 'viewport-fit=cover' in today
    with httpx.Client(base_url='http://127.0.0.1:8000',timeout=10,trust_env=False) as client:
        assert client.get('/api/routines').status_code==401
        private=client.get('/api/settings');assert private.status_code==401 and private.headers['cache-control']=='no-store'
        assert client.get('/api/hub/schedule').status_code==401
        assert client.get('/api/timer-checks').status_code==401
        destination=client.get('/return-today');assert destination.status_code==303
        assert destination.headers['location']=='/login?next=/return-today'
        manifest=client.get('/manifest.webmanifest');assert manifest.status_code==200
        data=manifest.json();assert data['name']=='今日航线' and data['display']=='standalone'
        assert any(icon.get('purpose')=='maskable' for icon in data['icons'])
        for icon in data['icons']:assert client.get(icon['src']).status_code==200
        worker=client.get('/sw.js');assert worker.status_code==200 and '__PWA_VERSION__' not in worker.text
        assert worker.headers['cache-control']=='no-cache' and worker.headers['service-worker-allowed']=='/'
        assert client.get('/offline').status_code==200 and client.get('/favicon.ico').status_code==200
    for service in ['daily-plan.service','daily-plan-ntfy.service','nginx.service','daily-plan-backup.timer','daily-plan-cert-renew.timer']:
        run(['systemctl','is-active','--quiet',service])
    return {'protected_pages':6,'static_files_match':len(static_files),'production_database':True,'notification_configured':True,'notification_channel':notifications['channel'],'unauthenticated_api':401,'services_active':True,'new_api_registered':True,'history_page':200,'pwa_public_resources':True,'pwa_standalone':True,'private_no_store':True,'auto_stop_api':True,'shared_execution_panel':True,'comparison_apis':2,'today_edit_controls':True,'today_content_surface':True,'return_today_redirect':True,'return_today_login_protected':True,'return_today_running_priority':True,'time_correction_api':True,'correction_schema':True,'shared_icon_controls':True,'network_recovery':True,'goal_border_in_timer_card':True,'short_screen_controls':True}


def migration(release, source, target):
    result=run([str(release/'.venv/bin/python'),str(release/'deploy/verify-migration.py'),str(source),str(target)],capture_output=True)
    return json.loads(result.stdout)


def stage(args,release):
    assert not release.exists(),'目标版本目录已存在，请核对，不覆盖'
    assert sha(args.source_archive)==args.archive_sha,'源码归档校验失败'
    release.mkdir(parents=True)
    with tarfile.open(args.source_archive) as archive:archive.extractall(release,filter='data')
    wheel_dir=Path(tempfile.mkdtemp(prefix='daily-plan-release-wheels-'))
    assert sha(args.wheel_archive)==args.wheel_sha,'依赖归档校验失败'
    wheel_dir.mkdir(exist_ok=True)
    with tarfile.open(args.wheel_archive) as archive:archive.extractall(wheel_dir,filter='data')
    run(['/usr/bin/python3','-m','venv',str(release/'.venv')])
    run([str(release/'.venv/bin/python'),'-m','pip','install','--no-index','--find-links',str(wheel_dir/'daily-plan-release-wheels'),'-r',str(wheel_dir/'daily-plan-release-requirements.txt')],stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(prefix='daily-plan-release-tests-') as temporary:
        test_env=dict(os.environ, APP_RUNTIME='development', DATABASE_PATH=str(Path(temporary)/'bootstrap.db'), DAILY_PLAN_BACKUP_DIR=str(Path(temporary)/'backups'))
        for key in ('DEEPSEEK_API_KEY','DAILY_PLAN_NTFY_URL','DAILY_PLAN_NTFY_TOPIC','DAILY_PLAN_NTFY_TOKEN'):
            test_env.pop(key,None)
        for key in tuple(test_env):
            if key.startswith(('DAILY_PLAN_WECOM_', 'DAILY_PLAN_PUSHPLUS_')):
                test_env.pop(key,None)
        result=subprocess.run([str(release/'.venv/bin/python'),'-m','pytest','-o','addopts=','-q','--tb=short'],cwd=release,capture_output=True,text=True,env=test_env)
    print(result.stdout.strip(),flush=True)
    if result.returncode:
        print(result.stderr,flush=True)
    result.check_returncode()
    (release/'release-version.txt').write_text(args.commit+'\n')
    print(json.dumps({'staged':str(release),'commit':args.commit,'isolated_tests':True,'archive_sha256':args.archive_sha,'dependencies_sha256':args.wheel_sha}),flush=True)


def precheck(release):
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
    destination=BACKUPS/f'precheck-pwa-{release.name[:7]}-{stamp}.db'
    backup(destination)
    result=migration(release,destination,BACKUPS/f'precheck-pwa-{release.name[:7]}-{stamp}-validated.db')
    print(json.dumps({'phase':'precheck','result':result},ensure_ascii=False),flush=True)


def switch(path):
    temporary=ROOT/'current.pwa-new'
    if temporary.is_symlink():temporary.unlink()
    assert not temporary.exists()
    temporary.symlink_to(path)
    temporary.replace(ROOT/'current')


def deploy(release):
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
    previous=(ROOT/'current').resolve()
    assert previous!=release
    environment_sha=sha(ENV)
    record={'commit':release.name,'previous_release':str(previous),'release':str(release),'started_at':datetime.now().astimezone().isoformat()}
    record_path=BACKUPS/f'deployment-pwa-{release.name[:7]}-{stamp}.json'
    final_backup=BACKUPS/f'predeploy-pwa-{release.name[:7]}-{stamp}.db'
    run(['systemctl','stop','daily-plan.service'])
    try:
        backup(final_backup)
        record['final_backup']=str(final_backup)
        validated=BACKUPS/f'predeploy-pwa-{release.name[:7]}-{stamp}-validated.db'
        record['migration']=migration(release,final_backup,validated)
        code='from app.database import initialize;initialize('+repr(str(DB))+')'
        run([str(release/'.venv/bin/python'),'-c',code],cwd=release)
        # 初始化后、应用启动前，与已验证副本逐表逐行核对。
        spec=importlib.util.spec_from_file_location('migration_check',release/'deploy/verify-migration.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        assert module.snapshot(DB)==module.snapshot(validated),'生产迁移与验证副本不一致'
        record['exact_data_match_before_start']=True
        switch(release)
        run(['systemctl','start','daily-plan.service'])
        record['verification']=verify_http(release)
        assert sha(ENV)==environment_sha,'生产配置被改变'
        record['environment_unchanged']=True
        record['completed_at']=datetime.now().astimezone().isoformat()
        record['status']='deployed'
    except Exception as error:
        record['status']='rolled_back'
        record['error_type']=type(error).__name__
        run(['systemctl','stop','daily-plan.service'])
        switch(previous)
        run(['systemctl','start','daily-plan.service'])
        record_path.write_text(json.dumps(record,ensure_ascii=False,indent=2))
        raise
    record_path.write_text(json.dumps(record,ensure_ascii=False,indent=2))
    print(json.dumps({'status':record['status'],'commit':release.name,'record':str(record_path),'backup':str(final_backup),'previous_release':str(previous),'verification':record['verification']},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['stage','precheck','deploy','verify'])
    parser.add_argument('commit')
    parser.add_argument('--release-root',default=str(ROOT/'releases'),help='stage可在部署账户的独立目录预验证；正式发布仍使用默认目录')
    parser.add_argument('--source-archive',default='/tmp/daily-plan-release-source.tar')
    parser.add_argument('--archive-sha')
    parser.add_argument('--wheel-archive',default='/tmp/daily-plan-release-wheels.tar.gz')
    parser.add_argument('--wheel-sha')
    args=parser.parse_args()
    assert re.fullmatch('[a-f0-9]{40}',args.commit)
    release=Path(args.release_root)/args.commit
    if args.mode in ('precheck','deploy','verify'):assert release==ROOT/'releases'/args.commit,'正式操作必须使用固定发布目录'
    if args.mode=='stage':stage(args,release)
    elif args.mode=='precheck':precheck(release)
    elif args.mode=='deploy':deploy(release)
    else:print(json.dumps(verify_http(release)))
