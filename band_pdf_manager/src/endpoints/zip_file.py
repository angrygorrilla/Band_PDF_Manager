import os
import zipfile


#zip all files in a given folder into a given zip file
#paths inside the zip are relative to src, so the zip doesn't contain the server's folder structure
def zipdir(src,dest_name):
    with zipfile.ZipFile(dest_name, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(src):
            for file in files:
                path=os.path.join(root, file)
                zipf.write(path, arcname=os.path.relpath(path, src))

if __name__=="__main__":
    zipdir('tst','zipfile.zip')
