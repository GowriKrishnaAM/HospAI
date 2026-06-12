from flask import *
from database import *
import uuid
import base64
# from newrsa import *



from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta  # for monthly increments



doctor=Blueprint('doctor',__name__)



def get_time_color(t):
    if "06:00 AM" in t: return "yellow"
    if "08:00 AM" in t: return "green"
    if "12:00 PM" in t: return "blue"
    if "01:00 PM" in t: return "orange"
    if "08:00 PM" in t: return "purple"
    if "10:00 PM" in t: return "dark"
    return "secondary"

@doctor.route('/doctor_upload_prescription', methods=['GET', 'POST'])
def doctor_upload_prescription():
    data = {}
    aid = request.args.get('aid')

    # ------------------ GET OR CREATE PRESCRIPTION ------------------
    q = "SELECT * FROM prescription WHERE appointment_id='%s'" % aid
    pres = select(q)

    if pres:
        pid = pres[0]['prescription_id']
    else:
        q = "INSERT INTO prescription VALUES (NULL,'%s',NOW())" % aid
        pid = insert(q)

    # ------------------ ADD MEDICINE ------------------
    if 'submit' in request.form:
        medicine_name = request.form['medicine']
        medicine_form = request.form['form']
        dose = request.form['dose']
        food = request.form['food']
        frequency = request.form['frequency']
        days = int(request.form['days'])
        notes = request.form['notes'].replace("'", "''")
        start_date = request.form['start_date']

        # Insert medicine
        q = """INSERT INTO prescription_medicine
        VALUES (NULL,'%s','%s','%s','%s','%s','%s','%s','%s','%s')""" % (
            pid, medicine_name, medicine_form, dose, food,
            frequency, days, notes, start_date
        )
        mid = insert(q)

        # Insert medicine times
        for t in request.form.getlist('time[]'):
            q = "INSERT INTO medicine_schedule VALUES (NULL,'%s','%s')" % (mid, t)
            insert(q)

        # ------------------ INSERT MEDICINE DATES BASED ON FREQUENCY ------------------
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")

        if frequency == "DAILY":
            for i in range(days):
                med_date = start_dt + timedelta(days=i)
                q = "INSERT INTO medicine_dates VALUES (NULL,'%s','%s')" % (mid, med_date.strftime("%Y-%m-%d"))
                insert(q)

        elif frequency == "WEEKLY":
            for i in range(days):
                med_date = start_dt + timedelta(weeks=i)
                q = "INSERT INTO medicine_dates VALUES (NULL,'%s','%s')" % (mid, med_date.strftime("%Y-%m-%d"))
                insert(q)

        elif frequency == "MONTHLY":
            for i in range(days):
                med_date = start_dt + relativedelta(months=i)
                q = "INSERT INTO medicine_dates VALUES (NULL,'%s','%s')" % (mid, med_date.strftime("%Y-%m-%d"))
                insert(q)

        elif frequency == "SOS":  # Only the selected date
            q = "INSERT INTO medicine_dates VALUES (NULL,'%s','%s')" % (mid, start_dt.strftime("%Y-%m-%d"))
            insert(q)

        flash("Medicine Added Successfully")
        return redirect(url_for('doctor.doctor_upload_prescription', aid=aid))

    # ------------------ VIEW MEDICINES ------------------
    q = """
    SELECT pm.*
    FROM prescription_medicine pm
    JOIN prescription p ON pm.prescription_id = p.prescription_id
    WHERE p.appointment_id='%s'
    """ % aid
    meds = select(q)

    medicines = []

    for m in meds:
        # Fetch times
        q = "SELECT ms.* FROM medicine_schedule ms WHERE ms.medicine_id='%s'" % (m['medicine_id'])
        times = select(q)
        for t in times:
            t['color'] = get_time_color(t['take_time'])

        # Fetch medicine dates
        q = "SELECT * FROM medicine_dates WHERE medicine_id='%s'" % m['medicine_id']
        med_dates = select(q)
        m['dates'] = [d['taken_date'] for d in med_dates] if med_dates else []

        m['times'] = times
        medicines.append(m)

    data['medicines'] = medicines
    today = datetime.today().strftime("%Y-%m-%d")

    return render_template(
        "doctor_upload_prescription.html",
        data=data,
        today=today
    )


















@doctor.route('/doctor_home')
def doctor_home():
	return render_template('doctor_home.html')

@doctor.route('/doctor_viewappointment')
def doctor_viewappointment():

	data={}
	did=session['did']
	q="SELECT *,concat(`patients`.`first_name`,' ',`patients`.`last_name`) AS patient_name,concat(`doctor`.`first_name`,' ',`doctor`.`last_name`) AS doctor_name FROM `appointments` INNER JOIN `doctor` USING (doctor_id) INNER JOIN patients USING(patient_id)  WHERE doctor_id='%s'"%(session['did'])
	res=select(q)
	print(q)
	data['appointment']=res
	if 'action' in request.args:
		action=request.args['action']
		aid=request.args['aid']
	else:
		action=None

	if action=='appoint':
		q="UPDATE `appointments` SET STATUS='appointed' WHERE appointment_id='%s'"%(aid)
		update(q)
	
		return redirect(url_for('doctor.doctor_viewappointment'))

	if action=='cancel':
		q="UPDATE `appointments` SET STATUS='cancelled' WHERE appointment_id='%s'"%(aid)
		update(q)

		return redirect(url_for('doctor.doctor_viewappointment'))

	return render_template('doctor_viewappointment.html',data=data)


@doctor.route('/doctor_fee',methods=['post','get'])
def doctor_fee():
	if 'submit' in request.form:
		fee=request.form['fee']
		aid=request.args['aid']
		q="update appointments set amount='%s' where appointment_id='%s'"%(fee,aid)
		update(q)
		flash("paid successfully...")
	return render_template('doctor_fee.html')


@doctor.route('/doctorviewfiles')
def doctorviewfiles():

	data={}
	pid=request.args['pid']
	data['pid']=pid

	if 'action' in request.args:
		action=request.args['action']
		mid=request.args['mid']
	else:
		action=None
	if action=="request":
		q="insert into requests values(null,'%s','%s',curdate(),'pending')" %(mid,session['did'])
		insert(q)
		return redirect(url_for('doctor.doctorviewfiles',pid=pid))
		
	q="select * from medical_records where patient_id='%s'" %(pid)
	res=select(q);
	data['files']=res


	return render_template('doctorviewfiles.html',data=data)

@doctor.route('/doctorviewequestedfiles', methods=['get','post'])
def  doctorviewequestedfiles():
	data={}
	pid=request.args['pid']
	did=session['did']
	q="SELECT * FROM  medical_records inner join requests USING(medical_record_id) where patient_id='%s' and requests.doctor_id='%s'" %(pid,did)
	print(q)
	res=select(q)
	print(res)
	data['val']=res
	
  
	if 'mid' in request.args:
		data['mid']=request.args['mid']
		print(data['mid'])
		return redirect(url_for('doctor.download',mid=request.args['mid']))


	return render_template("doctorviewequestedfiles.html",data=data)

@doctor.route('/doctor_managedisease',methods=['get','post'])
def doctor_managedisease():
	data={}
	q="select * from diseases where doctor_id='%s'" %(session['did'])
	res=select(q)
	data['diseases']=res
	if 'submit' in request.form:
		title=request.form['title']
		description=request.form['descri']
		symptoms=request.form['sym']
		date_time=request.form['dt']

		q="INSERT INTO `diseases`(`doctor_id`,`title`,`description`,`symptoms`,`date_time`)VALUES('%s','%s','%s','%s','%s')"%(session['did'],title,description,symptoms,date_time)
		insert(q)
		
		return redirect(url_for('doctor.doctor_managedisease'))

	return render_template('doctor_managedisease.html',data=data)

@doctor.route('/doctor_uploadmedicalreports',methods=['get','post'])
def doctor_uploadmedicalreports():
	data={}
	pid=request.args['pid']
	did=session['did']
	data['name']=request.args['name']
	q="select * from medical_records where doctor_id='%s' and patient_id='%s' and uploaded_by='doctor'"%(pid,did)
	res=select(q)
	data['upload']=res
	if 'submit' in request.form:
		pid=request.args['pid']
		did=session['did']
		file=request.files['file']
		path="static/uploads/"+str(uuid.uuid4())+file.filename
		file.save(path)

		# privatekey, publickey = generate_keys()
		# print("pub------"+str(publickey))
		# print("prvt---------" + str(privatekey))
     
		# with open('static/test.jpg', "rb") as imageFile:
		# 	data = base64.b64encode(imageFile.read()).decode('utf-8')
		# print("ghf",data)

		# file,val,keys=encrypt(path)
		# vals=str(vals).replace("'","''")
		# dd.upload (data, file.filename,pid,did)
		q="INSERT INTO `medical_records`(`patient_id`,`doctor_id`,`uploaded_by`,`file`,`date_time`)VALUES('%s','%s','doctor','%s',NOW())"%(pid,did,path)

		id=insert(q)
		flash("Successfully  Added....")
	return render_template('doctor_uploadmedicalreports.html',data=data)

# @doctor.route('/doctorviewpatients')
# def doctorviewpatients():

# 	data={}

# 	q="SELECT *,CONCAT(`first_name`,' ',`last_name`) AS patient_name FROM `appointments` INNER JOIN `patients` USING(patient_id) "
# 	res=select(q)
# 	data['appointment']=res
# 	return render_template("doctorviewpatients.html",data=data)

@doctor.route('/doctor_view_user',methods=['get','post'])
def doctor_view_user():
	data={}
	# q="SELECT *,appointments.status AS st FROM doctor INNER JOIN hospitals USING(hospital_id) INNER JOIN appointments USING(doctor_id) INNER JOIN patients USING(patient_id) WHERE `appointments`.`status`='appointed'"
	q="select * from patients inner join login using(login_id)"
	res=select(q)
	data['users']=res
	
	return render_template('doctorviewallpatients.html',data=data)

	





@doctor.route('/doctorviewrating')
def doctorviewrating():
	data={}
	did=session['did']
	q="select * from rating inner join patients using(patient_id) where doctor_id='%s'"%(did)
	print("lllllllllllll",q)
	res=select(q)
	data['rate']=res
	return render_template("doctorviewrating.html",data=data)






@doctor.route('/doctor_chat', methods=['GET','POST'])
def doctor_chat():
    data = {}

    pid = request.args.get('id')      # PATIENT login_id
    pname = request.args.get('name') # PATIENT name
    did = session['lid']             # DOCTOR login_id

    data['did'] = did
    data['pid'] = pid
    data['name'] = pname

    q = """SELECT * FROM messages 
           WHERE (sender_id='%s' AND receiver_id='%s') 
              OR (sender_id='%s' AND receiver_id='%s')
           ORDER BY date_time""" % (did, pid, pid, did)

    data['chat'] = select(q)

    if 'submit' in request.form:
        msg = request.form['msg']

        q = "INSERT INTO messages VALUES (null,'%s', 'doctor', '%s', 'patient', '%s', NOW())" % (did, pid, msg)
        insert(q)

        return redirect(url_for('doctor.doctor_chat', name=pname, id=pid))

    return render_template('doctor_chat.html', data=data)







@doctor.route('/admin_view_disease_symptom',methods=['get','post'])
def admin_view_disease_symptom():

	
	data={}
	q="select * from diseases " 
	res=select(q)
	data['diseases']=res
	if 'submit' in request.form:
		title=request.form['title']
		description=request.form['descri']
		q="INSERT INTO diseases VALUES(null,'%s','%s','%s')"%(session['did'],title,description)
		insert(q)
		flash("Disease added successfully..")
		return redirect(url_for('doctor.admin_view_disease_symptom'))
		
	if 'action' in request.args:
			action=request.args['action']
			d_id=request.args['disease_id']

	else:
		action=None

	if action=='delete':
		q="delete from diseases where disease_id='%s'"%(d_id)
		delete(q)
	
		flash("Deleted........!")
		return redirect(url_for('doctor.admin_view_disease_symptom'))

	if action=='update':
		hj="select * from diseases where disease_id='%s'"%(d_id)
		data['up']=select(hj)
	if "update" in request.form:
		title=request.form['title']
		description=request.form['descri']
		u="update diseases set title='%s',description='%s' where disease_id='%s'"%(title,description,d_id)
		update(u)
		return redirect(url_for('doctor.admin_view_disease_symptom',d_id=d_id))


	return render_template('admin_view_disease_symptom.html',data=data)

@doctor.route('/admin_manage_symptoms',methods=['get','post'])
def admin_manage_symptoms():
	
	data={}
	d_id=request.args['disease_id']
	q="select * from symptoms where disease_id='%s'"%(d_id) 
	res=select(q)
	data['symptoms']=res
	if 'submit' in request.form:
		sym=request.form['sym']
		d_id=request.args['disease_id']
		# symptoms=request.form['sym']
		# date_time=request.form['dt']

		q="insert into symptoms VALUES(null,'%s','%s')"%(d_id,sym)
		insert(q)
		flash("Added Successfully..")
		return redirect(url_for('doctor.admin_manage_symptoms',disease_id=d_id))
		
	if 'action' in request.args:
			action=request.args['action']
			symptoms_id=request.args['symptoms_id']

	else:
		action=None

	if action=='delete':
		d_id=request.args['disease_id']
		q="delete from symptoms where symptoms_id='%s'"%(symptoms_id)
		delete(q)
	
		flash("Deleted........!")
		return redirect(url_for('doctor.admin_manage_symptoms',disease_id=d_id))

	if action=='update':
		hj="select * from symptoms where symptoms_id='%s'"%(symptoms_id)
		data['up']=select(hj)
	if "update" in request.form:
		sym=request.form['sym']
		d_id=request.args['disease_id']
		
		u="update symptoms  set symptoms='%s' where symptoms_id='%s'"%(sym,symptoms_id)
		update(u)
		return redirect(url_for('doctor.admin_manage_symptoms',disease_id=d_id))

	return render_template('admin_manage_symptoms.html',data=data)



@doctor.route('/doctor_view_patient',methods=['get','post'])
def doctor_view_patient():
	data={}
	# q="SELECT *,appointments.status AS st FROM doctor INNER JOIN hospitals USING(hospital_id) INNER JOIN appointments USING(doctor_id) INNER JOIN patients USING(patient_id) WHERE `appointments`.`status`='appointed'"
	q="select * from patients inner join login using(login_id)"
	res=select(q)
	data['users']=res
	if 'action' in request.args:
		action=request.args['action']
		lid=request.args['lid']
	else:
		action=None
	if action=='delete':
		q="delete from patients where login_id='%s'"%(lid)
		delete(q)
		qq="delete from login where login_id='%s'"%(lid)
		delete(qq)
		flash('Deleted Successfully....')
		return redirect(url_for('doctor.doctor_view_patient'))
	return render_template('doctor_view_patient.html',data=data)



@doctor.route('/updateuserdetails',methods=['get','post'])
def updateuserdetails():
	data={}
	lid=request.args['lid']
	q="select * from patients where login_id='%s'"%(lid)
	data['up']=select(q)
	if 'submit' in request.form:
		fn=request.form['fn']
		ln=request.form['ln']
		place=request.form['Place']
		dob=request.form['dob']
		gen=request.form['gen']
		phone=request.form['phone']
		email=request.form['email']
		q="update patients set first_name='%s',last_name='%s',dob='%s',gender='%s',place='%s',phone='%s',email='%s'"%(fn,ln,dob,gen,place,phone,email)
		update(q)
		flash('Updated Successfully')
		return redirect(url_for('doctor.doctor_view_patient'))
	return render_template('updateuserdetails.html',data=data)






@doctor.route('/doctor_view_appointment')
def doctor_view_appointment():
    data = {}
    did = session['did']
    
    # Fetch appointments for this doctor where status is 'Paid'
    s = """
        SELECT * 
        FROM appointments 
        INNER JOIN patients USING(patient_id) 
        INNER JOIN scheduling USING(scheduling_id)  
        LEFT JOIN image USING(image_id)
        WHERE appointments.status='Paid' 
          AND appointments.doctor_id='%s'
    """ % (did)

    data['booking'] = select(s)
    return render_template('doctor_view_appointment.html', data=data)



@doctor.route('/doctor_view_files')
def doctor_view_files():
    
    data = {}
    
    
    s = " SELECT * FROM `image`"
    data['view'] = select(s)
    return render_template('doctor_view_files.html',data=data)


































