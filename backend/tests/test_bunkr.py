from types import SimpleNamespace
import pytest
from gallery_dl.extractor.bunkr import BunkrAlbumExtractor, BunkrMediaExtractor
from app.downloads.bunkr import install_bunkr_support


@pytest.mark.parametrize('signer,expected',[
 ('https://sign-fixture.cdn.cr/sign','https://sign-fixture.cdn.cr'),
 ('https://sign-fixture.cdn.cr.evil.example/sign',None),
 ('http://sign-fixture.cdn.cr/sign',None),
 ('https://127.0.0.1/sign',None),
 ('https://unrelated.example/sign',None),
])
def test_published_signer_preserves_native_request(monkeypatch,signer,expected):
 response=SimpleNamespace(url='https://bunkr.cr/f/fixture',status_code=200,text=f'var signUrl = "{signer}";')
 calls=[]
 def native(self,url,**kwargs):calls.append((url,kwargs));return response
 monkeypatch.setattr(BunkrAlbumExtractor,'request',native)
 install_bunkr_support();wrapped=BunkrAlbumExtractor.request;install_bunkr_support()
 assert BunkrAlbumExtractor.request is wrapped
 task=SimpleNamespace(root="https://bunkr.cr",root_sign=BunkrAlbumExtractor.root_sign)
 original=task.root_sign
 assert BunkrAlbumExtractor.request(task,response.url,headers={'X-Test':'yes'}) is response
 assert task.root_sign==(expected or original)
 assert calls==[(response.url,{'headers':{'X-Test':'yes'}})]


@pytest.mark.parametrize('url,status',[
 ('https://other.example/f/fixture',200),
 ('https://bunkr.cr/api/_001_v2',200),
 ('https://bunkr.cr/f/fixture',403),
])
def test_ignores_signer_outside_successful_source_pages(monkeypatch,url,status):
 response=SimpleNamespace(url=url,status_code=status,text='var signUrl = "https://sign-fixture.cdn.cr/sign";')
 monkeypatch.setattr(BunkrAlbumExtractor,'request',lambda *a,**kw:response)
 install_bunkr_support()
 task=SimpleNamespace(root="https://bunkr.cr",root_sign=BunkrAlbumExtractor.root_sign);original=task.root_sign
 BunkrAlbumExtractor.request(task,'https://bunkr.cr/f/fixture')
 assert task.root_sign==original
