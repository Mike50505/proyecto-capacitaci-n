import sys,sqlite3,tempfile,threading,unittest,json,urllib.request,urllib.error,http.cookiejar
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server

class PortalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();server.PRIVATE=Path(cls.tmp.name);server.DB=server.PRIVATE/'test.sqlite3';server.initialize()
        cls.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True);cls.thread.start();cls.base='http://127.0.0.1:'+str(cls.http.server_port)
        cls.password=(server.PRIVATE/'primer_acceso.txt').read_text(encoding='utf-8').split('Contraseña: ')[1].splitlines()[0]
    @classmethod
    def tearDownClass(cls):cls.http.shutdown();cls.http.server_close();cls.tmp.cleanup()
    def setUp(self):
        self.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));self.csrf=''
    def request(self,path,method='GET',data=None,csrf=True):
        headers={'Content-Type':'application/json','Origin':self.base}
        if self.csrf and csrf:headers['X-CSRF-Token']=self.csrf
        request=urllib.request.Request(self.base+'/api'+path,data=json.dumps(data).encode() if data is not None else None,method=method,headers=headers)
        try:
            with self.client.open(request) as response:
                raw=response.read()
                if response.headers.get('Content-Type')=='application/pdf':return response.status,raw
                content=raw.decode('utf-8-sig')
                return response.status,json.loads(content) if response.headers.get('Content-Type','').startswith('application/json') else content
        except urllib.error.HTTPError as exc:return exc.code,json.loads(exc.read())
    def login(self):
        code,data=self.request('/login','POST',{'username':'admin','password':self.password});self.assertEqual(code,200);self.csrf=data['csrf']
    def new_exam(self,title='Test',questions=None):
        e={'title':title,'category':'Prueba','description':'Prueba temporal','instructions':'Responde','pass_score':80,'questions':questions or [{'id':'q1','prompt':'Elige una','type':'single','points':2,'required':True,'options':['A','B'],'correct':'B'},{'id':'q2','prompt':'Explica','type':'long_text','points':3,'required':True,'correct':None}]}
        code,data=self.request('/admin/exams','POST',e);self.assertEqual(code,201,data);eid=data['id'];self.assertEqual(self.request('/admin/exams/'+eid+'/publish','POST',{})[0],200);return eid,e
    def start(self,eid,name='Participante sintético',payroll='TEST-001',shift='first'):
        code,data=self.request('/attempts','POST',{'exam_id':eid,'participant':{'name':name,'type':'employee','payroll':payroll,'department':'Pruebas','shift':shift}});self.assertEqual(code,201,data);return data
    def test_results_sort_and_export(self):
        self.login();eid,_=self.new_exam('Sort regression')
        ids=[]
        for name,payroll in [('Zeta','001'),('Alfa','999'),('Medio','050')]:
            a=self.start(eid,name,payroll)
            self.request('/attempts/'+a['token']+'/submit','POST',{'answers':{'q1':'B','q2':'Texto'}})
            ids.append(a['id'])
        query='/admin/results?exam='+eid
        self.assertEqual([r['id'] for r in self.request(query)[1]],ids[::-1])
        self.assertEqual([r['id'] for r in self.request(query+'&sort=oldest')[1]],ids)
        self.assertEqual([r['id'] for r in self.request(query+'&sort=name')[1]],[ids[1],ids[2],ids[0]])
        self.assertEqual([r['id'] for r in self.request(query+'&sort=payroll')[1]],[ids[0],ids[2],ids[1]])
        self.assertEqual(self.request(query+'&sort=unknown')[0],400)
        import csv,io
        rows=list(csv.reader(io.StringIO(self.request('/admin/export?exam='+eid+'&sort=oldest')[1])))
        self.assertEqual([int(r[0]) for r in rows[1:]],ids)

    def test_01_seed_and_no_public_keys(self):
        code,exams=self.request('/exams');self.assertEqual(code,200);self.assertEqual(len([x for x in exams if x['id'] in {f'exam-{i}' for i in range(1,7)}]),6)
        exam=self.request('/exams/exam-5')[1]['exam'];self.assertEqual(len(exam['questions']),10);self.assertTrue(all('correct' not in q and 'rubric' not in q for q in exam['questions']))
    def test_admin_requires_session_and_csrf(self):
        self.assertEqual(self.request('/admin/results')[0],403);self.login();self.assertEqual(self.request('/admin/exams','POST',{},csrf=False)[0],403)
    def test_private_per_answer_review_uses_saved_key(self):
        self.login()
        questions=[
            {'id':'choice','type':'single','prompt':'Elige','points':1,'required':True,'options':['A','B'],'correct':'B'},
            {'id':'match','type':'matching','prompt':'Relaciona','points':1,'required':True,'rows':['Uno','Dos','Tres','Cuatro'],'options':['1','2','3','4'],'correct':{'Uno':'1','Dos':'2','Tres':'3','Cuatro':'4'}},
            {'id':'number','type':'number','prompt':'Número','points':1,'required':True,'correct':'10','tolerance':0.5},
        ]
        eid,exam=self.new_exam('Revisión por respuesta',questions)
        attempt=self.start(eid);answers={'choice':'A','match':{'Uno':'1','Dos':'2','Tres':'3','Cuatro':'1'},'number':'10.4'}
        self.request('/attempts/'+attempt['token']+'/submit','POST',{'answers':answers})
        detail=self.request('/admin/results/'+str(attempt['id']))[1]
        review=detail['answer_review']
        self.assertEqual(review['choice']['status'],'incorrect');self.assertEqual(review['choice']['correct_answer'],'B')
        self.assertEqual(review['match']['status'],'partial');self.assertEqual(detail['grading']['match']['points'],0.75)
        self.assertEqual(review['match']['matched'],3);self.assertEqual(review['match']['total'],4)
        self.assertFalse(review['match']['items'][-1]['correct']);self.assertEqual(review['match']['items'][-1]['correct_answer'],'4')
        self.assertTrue(review['number']['answer_correct'])
        exam['questions'][0]['correct']='A';self.request('/admin/exams/'+eid,'PUT',exam);self.request('/admin/exams/'+eid+'/publish','POST',{})
        self.assertEqual(self.request('/admin/results/'+str(attempt['id']))[1]['answer_review']['choice']['correct_answer'],'B')
        public=self.request('/attempts/'+attempt['token'])[1]
        self.assertNotIn('answer_review',public);self.assertTrue(all('correct' not in q for q in public['exam']['questions']))
    def test_review_tables_multiple_and_missing_key(self):
        from answer_review import question_review
        table={'type':'table','points':1,'rows':['Medida'],'columns':['A','B'],'correct':{'0:0':'12 mm','0:1':'30'}}
        review=question_review(table,{'0:0':' 12 MM ','0:1':'31'},{'points':0.5})
        self.assertEqual(review['matched'],1);self.assertEqual(review['items'][1]['label'],'Medida / B')
        self.assertEqual(review['items'][1]['correct_answer'],'30')
        multiple={'type':'multiple','points':1,'options':['A','B','C'],'correct':['A','B']}
        review=question_review(multiple,['A','C'],{'points':0})
        self.assertTrue(review['items'][0]['selected']);self.assertTrue(review['items'][0]['correct'])
        self.assertFalse(review['items'][1]['selected']);self.assertTrue(review['items'][1]['correct'])
        self.assertTrue(review['items'][2]['selected']);self.assertFalse(review['items'][2]['correct'])
        manual=question_review({'type':'long_text','points':1},'Respuesta',{'points':0})
        self.assertFalse(manual['has_key']);self.assertEqual(manual['status'],'incorrect');self.assertIsNone(manual['correct_answer'])

    def test_screen_pdf_long_answers_and_feedback(self):
        from evaluation_pdf import evaluation_pdf
        from pypdf import PdfReader
        from io import BytesIO
        exam={'title':'PDF digital','questions':[{'id':'long','type':'long_text','prompt':'Explica','points':1},{'id':'match','type':'matching','prompt':'Relaciona','points':1,'rows':['Uno','Dos'],'options':['1','2'],'correct':{'Uno':'1','Dos':'2'}}]}
        answers={'long':'Respuesta extensa para validar la lectura. '*350,'match':{'Uno':'1','Dos':'1'}}
        grading={'long':{'points':1},'match':{'points':0.5}}
        result={'id':1,'version':1,'participant':{'name':'Persona de prueba','payroll':'00072','type':'employee','department':'Pruebas'},'summary':server.summary(exam,grading),'answers':answers,'grading':grading}
        pdf=evaluation_pdf(exam,server.ROOT,result)
        reader=PdfReader(BytesIO(pdf));self.assertGreater(len(reader.pages),2)
        text=' '.join(' '.join(page.extract_text() for page in reader.pages).split())
        self.assertEqual(text.count('extensa'),350);self.assertEqual(text.count('validar'),350);self.assertEqual(text.count('lectura.'),350)
        self.assertIn('1 de 2 respuestas correctas',text);self.assertIn('Incorrecta',text);self.assertIn('Respuesta correcta',text)

    def test_document_text_public_version_and_pdf(self):
        from pypdf import PdfReader
        from io import BytesIO
        self.login();eid,exam=self.new_exam('Documento con identidad')
        original={'top_text':'ENCABEZADO ORIGINAL','revision_text':'Revisión 07','footer_left':'Fecha de elaboración 06/11/2026','footer_center':'Manufacturas de prueba','footer_right':'FO-PRUEBA-07'}
        exam['document']=original
        self.assertEqual(self.request('/admin/exams/'+eid,'PUT',exam)[0],200)
        self.request('/admin/exams/'+eid+'/publish','POST',{})
        public=self.request('/exams/'+eid)[1]['exam'];self.assertEqual(public['document'],original)
        attempt=self.start(eid)
        self.request('/attempts/'+attempt['token']+'/submit','POST',{'answers':{'q1':'B','q2':'Respuesta'}})
        exam['document']={**original,'top_text':'ENCABEZADO CAMBIADO'}
        self.request('/admin/exams/'+eid,'PUT',exam);self.request('/admin/exams/'+eid+'/publish','POST',{})
        self.assertEqual(self.request('/attempts/'+attempt['token'])[1]['exam']['document'],original)
        code,pdf=self.request('/admin/results/'+str(attempt['id'])+'/pdf');self.assertEqual(code,200)
        for page in PdfReader(BytesIO(pdf)).pages:
            text=page.extract_text()
            for value in original.values():self.assertIn(value,text)
            self.assertNotIn('ENCABEZADO CAMBIADO',text)
        bad={**exam,'document':{'top_text':123}}
        self.assertEqual(self.request('/admin/exams/'+eid,'PUT',bad)[0],400)
        seeded=self.request('/exams/exam-2')[1]['exam']['document']
        self.assertIn('09/07/2025',seeded['footer_left']);self.assertEqual(seeded['footer_right'],'FO-RH-14')

    def test_missing_format_footer_uses_reference(self):
        from exam_document import document_settings
        from evaluation_pdf import evaluation_pdf
        from pypdf import PdfReader
        from io import BytesIO
        for exam in ({'id':'exam-new'},{'id':'exam-new','document':{'footer_left':'','footer_right':' '}}):
            settings=document_settings(exam)
            self.assertEqual(settings['footer_left'],'Fecha de Elaboración 09/07/2025, Rev. 01')
            self.assertEqual(settings['footer_right'],'FO-RH-14')
        self.assertEqual(document_settings({'id':'exam-1'})['footer_right'],'FO-RH-13')
        self.login();eid,exam=self.new_exam('Formato de prueba')
        document=self.request('/exams/'+eid)[1]['exam']['document']
        self.assertIn('09/07/2025',document['footer_left']);self.assertEqual(document['footer_right'],'FO-RH-14')
        code,pdf=self.request('/admin/exams/'+eid+'/pdf');self.assertEqual(code,200)
        for page in PdfReader(BytesIO(pdf)).pages:
            text=page.extract_text();self.assertIn('09/07/2025',text);self.assertIn('FO-RH-14',text)
    def test_pdf_permissions_snapshot_answers_and_grades(self):
        from pypdf import PdfReader
        from io import BytesIO
        self.assertEqual(self.request('/admin/results/1/pdf')[0],403)
        self.login();eid,exam=self.new_exam('Evaluación con acentos')
        attempt=self.start(eid,'Persona de prueba','00072')
        endpoint='/admin/results/'+str(attempt['id'])+'/pdf'
        self.assertEqual(self.request(endpoint)[0],404)
        self.request('/attempts/'+attempt['token']+'/submit','POST',{'answers':{'q1':'B','q2':'Respuesta original con ñ'}})
        code,data=self.request(endpoint);self.assertEqual(code,200);self.assertTrue(data.startswith(b'%PDF-'))
        text='\n'.join(page.extract_text() for page in PdfReader(BytesIO(data)).pages)
        for value in ['Evaluación con acentos','00072','Persona de prueba','Respuesta original con ñ','Pendiente de revisión']:
            self.assertIn(value,text)
        self.request('/admin/results/'+str(attempt['id']),'POST',{'grading':{'q2':{'points':3,'feedback':'Revisión completa'}}})
        exam['title']='Nombre cambiado después';self.request('/admin/exams/'+eid,'PUT',exam)
        code,data=self.request(endpoint)
        text='\n'.join(page.extract_text() for page in PdfReader(BytesIO(data)).pages)
        self.assertIn('Evaluación con acentos',text);self.assertNotIn('Nombre cambiado después',text)
        self.assertIn('100.0%',text);self.assertIn('Revisión completa',text)
        code,blank=self.request('/admin/exams/'+eid+'/pdf');self.assertEqual(code,200)
        blank_text='\n'.join(page.extract_text() for page in PdfReader(BytesIO(blank)).pages)
        self.assertIn('Nombre cambiado después',blank_text);self.assertNotIn('Respuesta original con ñ',blank_text)
    def test_submit_review_dashboard_and_idempotence(self):
        self.login();eid,e=self.new_exam();attempt=self.start(eid);token=attempt['token'];answers={'q1':'B','q2':'Respuesta de prueba'}
        self.assertEqual(self.request('/attempts/'+token,'PUT',{'answers':answers})[0],200)
        first=self.request('/attempts/'+token+'/submit','POST',{'answers':answers});self.assertEqual(first[1]['status'],'pending_review');self.assertEqual(first[1]['summary']['earned'],2)
        repeat=self.request('/attempts/'+token+'/submit','POST',{'answers':{}});self.assertEqual(repeat[1],first[1])
        self.assertEqual(self.request('/attempts/'+token,'PUT',{'answers':{}})[0],400)
        detail=self.request('/admin/results/'+str(attempt['id']))[1];self.assertEqual(detail['grading']['q1']['points'],2)
        bad=self.request('/admin/results/'+str(attempt['id']),'POST',{'grading':{'q2':{'points':4}}});self.assertEqual(bad[0],400)
        reviewed=self.request('/admin/results/'+str(attempt['id']),'POST',{'grading':{'q2':{'points':3,'feedback':'Correcta'}}});self.assertEqual(reviewed[1]['summary']['score'],100)
        dashboard=self.request('/admin/dashboard?exam='+eid)[1];self.assertEqual(dashboard['total'],1);self.assertEqual(dashboard['pending'],0);self.assertEqual(dashboard['average'],100)
        public=self.request('/attempts/'+token)[1];self.assertNotIn('grading',public);self.assertTrue(all('correct' not in q for q in public['exam']['questions']))
    def test_versions_preserve_attempts(self):
        self.login();eid,e=self.new_exam();attempt=self.start(eid);e['title']='Versión modificada';e['questions'][0]['correct']='A';self.request('/admin/exams/'+eid,'PUT',e);self.request('/admin/exams/'+eid+'/publish','POST',{})
        old=self.request('/attempts/'+attempt['token'])[1];self.assertEqual(old['exam_title'],'Test');self.assertEqual(old['version'],1)
        submitted=self.request('/attempts/'+attempt['token']+'/submit','POST',{'answers':{'q1':'B','q2':'Texto'}})[1];self.assertEqual(submitted['summary']['earned'],2)
    def test_required_and_unrecognized_options(self):
        self.login();eid,e=self.new_exam();attempt=self.start(eid);base='/attempts/'+attempt['token']
        self.assertEqual(self.request(base+'/submit','POST',{'answers':{'q1':'B'}})[0],400)
        self.assertEqual(self.request(base,'PUT',{'answers':{'q1':'NO EXISTE'}})[0],400)
    def test_table_and_marks_validation(self):
        table={'id':'t','type':'table','rows':['A','B'],'columns':['Valor'],'prompt':'Tabla','required':True,'points':1}
        with self.assertRaises(ValueError):server.validate_answers({'questions':[table]},{'t':{'0:0':'1'}},True)
        mark={'id':'m','type':'image_mark','prompt':'Marca','required':True,'points':1,'mark_labels':True}
        with self.assertRaises(ValueError):server.validate_answer(mark,[{'x':1.2,'y':0.2}])
        with self.assertRaises(ValueError):server.validate_answer(mark,[{'x':0.2,'y':0.2}])
        server.validate_answer(mark,[{'x':0.2,'y':0.3,'label':'Mordaza'}])
    def test_csv_formula_protection(self):
        self.login();eid,e=self.new_exam();attempt=self.start(eid,'=SUM(1,2)');self.request('/attempts/'+attempt['token']+'/submit','POST',{'answers':{'q1':'B','q2':'Texto'}})
        code,data=self.request('/admin/export?exam='+eid);self.assertEqual(code,200);self.assertIn("'=SUM",data)
    def test_employee_payroll_required(self):
        self.assertEqual(self.request('/attempts','POST',{'exam_id':'exam-5','participant':{'name':'Test empleado','type':'employee','payroll':''}})[0],400)
    def test_archive_removes_public_entry(self):
        self.login();eid,e=self.new_exam();self.request('/admin/exams/'+eid+'/archive','POST',{});self.assertEqual(self.request('/exams/'+eid)[0],404)
    def test_draft_persists_and_is_not_published(self):
        self.login();e={'title':'Borrador persistente','category':'Prueba','questions':[{'id':'q','type':'text','prompt':'Pregunta','points':1,'correct':None}]};code,data=self.request('/admin/exams','POST',e);self.assertEqual(code,201);self.assertEqual(self.request('/exams/'+data['id'])[0],404)
        with server.connect() as connection:self.assertEqual(json.loads(connection.execute('SELECT draft FROM exams WHERE id=?',(data['id'],)).fetchone()[0])['title'],e['title'])
    def test_ordering_keys_require_a_complete_permutation(self):
        self.login()
        q={'id':'steps','type':'ordering','prompt':'Ordena los pasos','points':3,'required':True,
           'options':['Revisar resultado','Preparar equipo','Realizar medición'],'correct':{'0':'3','1':'1','2':'2'}}
        for key in [{'0':'1','1':'1','2':'3'},{'0':'3','1':'1'},{'0':'0','1':'1','2':'2'},
                    {'0':3,'1':1,'2':2},{'0':'4','1':'1','2':'2'},{'extra':'3','1':'1','2':'2'},['3','1','2']]:
            with self.subTest(key=key):
                self.assertEqual(self.request('/admin/exams','POST',{'title':'Clave inválida','questions':[{**q,'correct':key}]})[0],400)
        self.assertEqual(self.request('/admin/exams','POST',{'title':'Un paso','questions':[{**q,'options':['Único'],'correct':None}]})[0],400)
        self.assertEqual(self.request('/admin/exams','POST',{'title':'Pasos repetidos','questions':[{**q,'options':['Mismo','Mismo'],'correct':None}]})[0],400)
        server.validate_exam({'title':'Manual','questions':[{**q,'correct':None}]})

    def test_ordering_attempt_autosave_grade_review_pdf_and_saved_version(self):
        from io import BytesIO
        from pypdf import PdfReader
        self.login()
        q={'id':'steps','type':'ordering','prompt':'Ordena los pasos','points':3,'required':True,
           'options':['Revisar resultado','Preparar equipo','Realizar medición'],'correct':{'0':'3','1':'1','2':'2'}}
        eid,exam=self.new_exam('Secuencia de medición',[q])
        public=self.request('/exams/'+eid)[1]['exam']['questions'][0]
        self.assertEqual(public['options'],q['options']);self.assertNotIn('correct',public)
        attempt=self.start(eid);url='/attempts/'+attempt['token']
        partial={'0':'','1':'1','2':''}
        self.assertEqual(self.request(url,'PUT',{'answers':{'steps':partial}})[0],200)
        self.assertEqual(self.request(url)[1]['answers']['steps'],partial)
        self.assertEqual(self.request(url+'/submit','POST',{'answers':{'steps':partial}})[0],400)
        for value in [{'0':'1','1':'1','2':'3'},{'0':'4'},{'extra':'1'},{'0':True},{'0':'1.5'}]:
            self.assertEqual(self.request(url,'PUT',{'answers':{'steps':value}})[0],400)
        code,result=self.request(url+'/submit','POST',{'answers':{'steps':q['correct']}})
        self.assertEqual(code,200,result)
        self.assertEqual(result['summary']['score'],100)
        wrong=self.start(eid,payroll='TEST-ORDER-002')
        self.assertEqual(self.request('/attempts/'+wrong['token']+'/submit','POST',{'answers':{'steps':{'0':'2','1':'1','2':'3'}}})[0],200)
        detail=self.request('/admin/results/'+str(wrong['id']))[1]
        self.assertEqual(detail['grading']['steps']['points'],0)
        self.assertEqual(detail['answer_review']['steps']['matched'],1)
        self.assertEqual(detail['answer_review']['steps']['items'][0]['label'],'Revisar resultado')
        code,pdf=self.request('/admin/results/'+str(wrong['id'])+'/pdf')
        self.assertEqual(code,200)
        text='\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
        self.assertIn('Revisar resultado',text);self.assertIn('Posición correcta',text)
        self.assertEqual(self.request('/admin/exams/'+eid+'/pdf')[0],200)
        exam['questions'][0]['correct']={'0':'1','1':'2','2':'3'}
        self.request('/admin/exams/'+eid,'PUT',exam);self.request('/admin/exams/'+eid+'/publish','POST',{})
        saved=self.request('/admin/results/'+str(attempt['id']))[1]
        self.assertEqual(saved['answer_review']['steps']['correct_answer'],{'0':'3','1':'1','2':'2'})
        self.assertEqual(saved['summary']['score'],100)

    def test_ordering_optional_manual_and_complete_detection(self):
        q={'id':'s','type':'ordering','options':['Tercero','Primero','Segundo'],'required':False,'points':5,'correct':None}
        server.validate_answers({'questions':[q]},{},True)
        with self.assertRaises(ValueError):server.validate_answers({'questions':[q]},{'s':{'0':'1'}},True)
        answer={'0':'3','1':'1','2':'2'}
        self.assertTrue(server.complete_ordering(q,answer))
        self.assertIsNone(server.autograde({'questions':[q]},{'s':answer})['s']['points'])

    def test_automatic_types(self):
        questions=[{'id':'n','type':'number','points':2,'correct':25.4,'tolerance':0.01},{'id':'m','type':'multiple','points':2,'correct':['A','C']},{'id':'r','type':'matching','points':2,'correct':{'uno':'A','dos':'B'}}]
        g=server.autograde({'questions':questions},{'n':'25.405','m':['C','A'],'r':{'uno':'A','dos':'A'}});self.assertEqual([g[x]['points'] for x in ['n','m','r']],[2,2,1])
    def test_origin_rejected(self):
        req=urllib.request.Request(self.base+'/api/login',data=b'{}',headers={'Origin':'https://example.invalid','Content-Type':'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as caught:self.client.open(req)
        self.assertEqual(caught.exception.code,403)
    def test_trainer_permissions_and_deactivation(self):
        self.login();owner_client=self.client;owner_csrf=self.csrf
        username='trainer_test';password='SyntheticPassword2026'
        code,created=self.request('/admin/users','POST',{'username':username,'password':password,'full_name':'Capacitador sintético','role':'administrator'})
        self.assertEqual(code,201,created)
        user=self.request('/admin/users')[1][-1];self.assertEqual(user['role'],'trainer');self.assertNotIn('password_hash',user)
        self.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));self.csrf=''
        code,login=self.request('/login','POST',{'username':username,'password':password});self.assertEqual(code,200);self.assertFalse(login['manage_users']);self.csrf=login['csrf']
        self.assertEqual(self.request('/admin/users')[0],403)
        self.assertEqual(self.request('/admin/users','POST',{'username':'forbidden','password':password})[0],403)
        self.assertEqual(self.request('/admin/users/'+str(created['id']),'PUT',{'role':'administrator','active':True})[0],403)
        self.assertEqual(self.request('/admin/dashboard')[0],200)
        self.new_exam('Examen creado por encargado')
        trainer_client=self.client;trainer_csrf=self.csrf;self.client=owner_client;self.csrf=owner_csrf
        self.assertEqual(self.request('/admin/users/'+str(created['id']),'PUT',{'full_name':'Capacitador','active':False})[0],200)
        self.client=trainer_client;self.csrf=trainer_csrf;self.assertEqual(self.request('/admin/dashboard')[0],403)
    def test_owner_cannot_be_deactivated(self):
        self.login();owner=next(u for u in self.request('/admin/users')[1] if u['role']=='administrator')
        self.assertEqual(self.request('/admin/users/'+str(owner['id']),'PUT',{'active':False})[0],400)
    def test_payroll_history_counts_archive_restore(self):
        self.login();eid,_=self.new_exam('Seguimiento por nómina');submitted=[]
        for payroll in ['00072','00072','72']:
            a=self.start(eid,payroll=payroll);self.request('/attempts/'+a['token']+'/submit','POST',{'answers':{'q1':'B','q2':'Respuesta'}});submitted.append(a)
        query='?exam='+eid+'&payroll=00072'
        self.assertEqual(self.request('/admin/dashboard?exam='+eid)[1]['recent'][0]['id'],submitted[-1]['id'])
        rows=self.request('/admin/results'+query)[1];self.assertEqual(len(rows),2);self.assertTrue(all(r['exam_attempts']==2 for r in rows))
        stats=self.request('/admin/dashboard'+query)[1];self.assertEqual(stats['total'],2);self.assertEqual(stats['by_payroll'][0]['payroll'],'00072');self.assertEqual(stats['by_payroll'][0]['attempts'],2);self.assertEqual(stats['by_payroll'][0]['exams'][0]['attempts'],2)
        path='/admin/results/'+str(submitted[0]['id'])+'/history'
        self.assertEqual(self.request(path,'POST',{'archived':True,'reason':''})[0],400)
        self.assertEqual(self.request(path,'POST',{'archived':True,'reason':'Registro de prueba duplicado'})[0],200)
        self.assertEqual(self.request('/admin/dashboard'+query)[1]['total'],1)
        hidden=self.request('/admin/results'+query+'&history=archived')[1];self.assertEqual(len(hidden),1);self.assertTrue(hidden[0]['archived'])
        self.assertEqual(self.request('/attempts/'+submitted[0]['token'])[0],404)
        self.assertEqual(self.request('/admin/results/'+str(submitted[0]['id']),'POST',{'grading':{}})[0],400)
        self.request(path,'POST',{'archived':False,'reason':'Restauración de prueba'})
        self.assertEqual(self.request('/admin/dashboard'+query)[1]['total'],2)
        self.assertEqual(self.request('/attempts/'+submitted[0]['token'])[0],200)
        exported=self.request('/admin/export'+query)[1];self.assertIn('00072',exported);self.assertIn('Intentos del mismo examen',exported)
        with server.connect() as c:self.assertEqual(c.execute('SELECT count(*) FROM audit WHERE object_id=? AND action IN (?,?)',(str(submitted[0]['id']),'attempt_archived','attempt_restored')).fetchone()[0],2)
    def test_shift_required_and_filters_dashboard_results_history_export(self):
        self.login();eid,_=self.new_exam('Turnos')
        participant={'name':'Sin turno','type':'employee','payroll':'T-000','department':'Pruebas'}
        self.assertEqual(self.request('/attempts','POST',{'exam_id':eid,'participant':participant})[0],400)
        self.assertEqual(self.request('/attempts','POST',{'exam_id':eid,'participant':{**participant,'shift':'night'}})[0],400)
        ids={}
        for name,shift in [('Mañana Uno','first'),('Mañana Dos','first'),('Tarde Uno','second')]:
            a=self.start(eid,name,'T-'+name[-3:],shift);self.request('/attempts/'+a['token']+'/submit','POST',{'answers':{'q1':'B','q2':'Texto'}});ids[name]=a['id']
        base='?exam='+eid
        self.assertEqual(len(self.request('/admin/results'+base)[1]),3)
        self.assertEqual(len(self.request('/admin/results'+base+'&shift=both')[1]),3)
        first=self.request('/admin/results'+base+'&shift=first')[1];self.assertEqual({r['participant']['shift'] for r in first},{'first'});self.assertEqual(len(first),2)
        stats=self.request('/admin/dashboard'+base+'&shift=second')[1];self.assertEqual(stats['total'],1);self.assertEqual(stats['by_shift'],{'first':0,'second':1,'none':0})
        self.assertEqual(self.request('/admin/dashboard'+base)[1]['by_shift'],{'first':2,'second':1,'none':0})
        self.assertEqual(self.request('/admin/results'+base+'&shift=night')[0],400)
        self.request('/admin/results/'+str(ids['Tarde Uno'])+'/history','POST',{'archived':True,'reason':'Prueba de turno'})
        self.assertEqual(len(self.request('/admin/results'+base+'&history=archived&shift=second')[1]),1)
        self.assertEqual(len(self.request('/admin/results'+base+'&history=archived&shift=first')[1]),0)
        exported=self.request('/admin/export'+base+'&shift=first')[1]
        self.assertIn('Turno',exported);self.assertIn('Primer turno (mañana)',exported);self.assertNotIn('Tarde Uno',exported)
        code,pdf=self.request('/admin/results/'+str(ids['Mañana Uno'])+'/pdf');self.assertEqual(code,200);self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertEqual(self.request('/exams/'+eid)[0],200)

    def test_admin_can_assign_or_change_shift_of_previous_attempts(self):
        self.login();eid,_=self.new_exam('Turno editable')
        a=self.start(eid,'Resultado anterior','T-OLD','first');self.request('/attempts/'+a['token']+'/submit','POST',{'answers':{'q1':'B','q2':'Texto'}})
        with closing(sqlite3.connect(server.DB)) as c, c:
            p=json.loads(c.execute('SELECT participant FROM attempts WHERE id=?',(a['id'],)).fetchone()[0]);p.pop('shift');c.execute('UPDATE attempts SET participant=? WHERE id=?',(json.dumps(p),a['id']))
        base='?exam='+eid;url='/admin/results/'+str(a['id'])+'/shift'
        self.assertEqual(self.request('/admin/dashboard'+base)[1]['by_shift'],{'first':0,'second':0,'none':1})
        self.assertEqual(self.request(url,'POST',{'shift':'night'})[0],400)
        self.assertEqual(self.request('/admin/results/999999/shift','POST',{'shift':'first'})[0],404)
        code,body=self.request(url,'POST',{'shift':'second'});self.assertEqual(code,200);self.assertEqual(body['shift'],'second')
        self.assertEqual(len(self.request('/admin/results'+base+'&shift=second')[1]),1)
        self.request(url,'POST',{'shift':'first'})
        self.assertEqual(self.request('/admin/dashboard'+base)[1]['by_shift'],{'first':1,'second':0,'none':0})
        self.assertEqual(self.request('/admin/results/'+str(a['id']))[1]['participant']['shift'],'first')
        with closing(sqlite3.connect(server.DB)) as c, c:
            changes=[json.loads(d) for (d,) in c.execute("SELECT details FROM audit WHERE action='attempt_shift_changed' AND object_id=? ORDER BY id",(str(a['id']),))]
        self.assertEqual([(d['from'],d['to']) for d in changes],[(None,'second'),('second','first')])

if __name__=='__main__':unittest.main()
