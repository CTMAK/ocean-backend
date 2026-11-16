"""Prepared Backend rollout; database schema remains at migration 0008."""
import os,pathlib,re,shutil,subprocess,sys,tarfile,time,urllib.request
archive,revision=sys.argv[1:];assert re.fullmatch(r'[0-9a-f]{40}',revision)
root=pathlib.Path('/opt/ocean-backend');app=root/'app';tag='20261116-files-'+revision[:8]
release=root/('release-'+tag);backup=root/('rollback-'+tag)
release.mkdir()
with tarfile.open(archive) as package:package.extractall(release,filter='data')
assert (release/'DEPLOY_REVISION').read_text().strip()==revision
backups=pathlib.Path('/var/backups/ocean-backend');backups.mkdir(mode=0o700,exist_ok=True);backups.chmod(0o700)
with open(backups/('before-'+tag+'.dump'),'xb') as output:
    os.fchmod(output.fileno(),0o600)
    subprocess.run(['runuser','-u','postgres','--','pg_dump','-Fc','ocean_backend'],stdout=output,check=True)
shutil.copytree(app,backup)
subprocess.run(['systemctl','stop','ocean-backend-api','ocean-backend-worker'],check=True)
try:
    subprocess.run(['rsync','-a',str(release)+'/',str(app)+'/'],check=True)
    (app/'REVISION').write_text(revision+'\n')
    subprocess.run(['systemctl','start','ocean-backend-worker','ocean-backend-api'],check=True)
    for _ in range(45):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8080/ready',timeout=3) as response:assert response.status==200
            print('Backend file changes release ready');break
        except (OSError,AssertionError):time.sleep(1)
    else:raise RuntimeError('Backend readiness failed')
except BaseException:
    subprocess.run(['systemctl','stop','ocean-backend-api','ocean-backend-worker'],check=True)
    subprocess.run(['rsync','-a',str(backup)+'/',str(app)+'/'],check=True)
    subprocess.run(['systemctl','start','ocean-backend-worker','ocean-backend-api'],check=True)
    raise
