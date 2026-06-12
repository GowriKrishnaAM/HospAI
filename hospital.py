from flask import *
from database import *
import uuid

hospital=Blueprint('hospital',__name__)

@hospital.route('/hospitalhome')
def hospitalhome():
	return render_template('hospitalhome.html')

@hospital.route('/hospitals_view_patients')
def hospitals_view_patients():

	data={}

	q="SELECT * FROM `patients` "
	res=select(q)
	data['patients']=res

	return render_template('hospitals_view_patients.html',data=data)

@hospital.route('/hospitals_view_appointment')
def hospitals_view_appointment():
	data={}
	q="SELECT *,CONCAT(`patients`.`first_name`,' ',`patients`.`last_name`) AS patient_name,CONCAT(`doctor`.`dfirst_name`,' ',`doctor`.`dlast_name`) AS doctor_name FROM `appointments` INNER JOIN `doctor` USING (doctor_id) INNER JOIN patients USING(patient_id) WHERE  hospital_id='%s'"%(session['hid'])
	res=select(q)
	data['appoinment']=res
	if 'action' in request.args:
		action=request.args['action']
		appointment_id=request.args['appointment_id']
		if action=='accept':
			q="update appointments set status='appointed' where appointment_id='%s'"%(appointment_id)
			update(q)
			print(q)
			flash("Appointed succesfully")
			return redirect(url_for('hospital.hospitals_view_appointment'))

		if action=='reject':
			q="update appointments set status='cancelled' where appointment_id='%s'"%(appointment_id)
			update(q)
			flash("Rejected succesfully")
			return redirect(url_for('hospital.hospitals_view_appointment'))

	return render_template('hospitals_view_appointment.html',data=data)

@hospital.route('/hospital_manage_departments', methods=['GET', 'POST'])
def hospital_manage_departments():
    data = {}
    hid = session.get('hid')
    
    # Handle addition
    if 'submit' in request.form:
        dname = request.form.get('dname')
        if dname:
            q = "INSERT INTO `departments` (`hospital_id`, `department_name`) VALUES ('%s', '%s')"%(hid, dname)
            insert(q)
            flash("Department added successfully")
        return redirect(url_for('hospital.hospital_manage_departments'))
    
    # Handle deletion
    action = request.args.get('action')
    did = request.args.get('did')  # Make sure the delete request includes ?action=delete&did=ID
    if action == 'delete' and did:
        q = "DELETE FROM `departments` WHERE `department_id`=%s"%(did)
        delete(q)
        flash("Department deleted successfully")
        return redirect(url_for('hospital.hospital_manage_departments'))
    
    # Fetch departments for display
    q = "SELECT * FROM `departments` WHERE `hospital_id`=%s"%(hid)
    data['department'] = select(q)
    
    return render_template('hospital_manage_departments.html', data=data)

@hospital.route('/hospital_managedoctors', methods=['GET', 'POST'])
def hospital_managedoctors():
    data = {}

    # Fetch all departments for the hospital
    q_dept = "SELECT * FROM departments WHERE hospital_id='%s'" % (session['hid'])
    data['dept'] = select(q_dept)

    # ✅ FIX: Fetch doctors for the hospital (use hospital_id, not doctor_id)
    q_doc = "SELECT * FROM doctor WHERE hospital_id='%s'" % (session['hid'])
    data['doctors'] = select(q_doc)

    # Handle doctor registration
    if 'submit' in request.form:
        uname = request.form['uname']
        passs = request.form['pword']
        fname = request.form['fname']
        lname = request.form['lname']
        place = request.form['place']
        phone = request.form['phone']
        email = request.form['email']
        quali = request.form['qualification']
        dep = request.form['dep']
        photo = request.files['photo']

        # Save photo
        path = "static/images/" + str(uuid.uuid4()) + photo.filename
        photo.save(path)

        # Insert login entry
        q_login = "INSERT INTO login VALUES (NULL, '%s', '%s', 'doctor')" % (uname, passs)
        login_id = insert(q_login)

        # ✅ FIX: Include hospital_id while inserting doctor
        q_doctor = """INSERT INTO doctor 
                      VALUES (NULL, '%s', '%s','%s', '%s', '%s', '%s', '%s', '%s', '%s', '%s')""" % (
                        login_id,session['hid'], dep, fname, lname, place, phone, email, path, quali
                      )
        insert(q_doctor)
    

        flash("✅ Doctor Registered Successfully")
        return redirect(url_for('hospital.hospital_managedoctors'))

    # Handle delete action
    action = request.args.get('action')
    did = request.args.get('did')
    lid = request.args.get('lid')

    if action == 'delete' and did and lid:
        delete("DELETE FROM doctor WHERE doctor_id='%s'" % did)
        delete("DELETE FROM login WHERE login_id='%s'" % lid)
        flash("🗑️ Doctor Deleted Successfully")
        return redirect(url_for('hospital.hospital_managedoctors'))

    # Handle update action
    if action == 'update' and did:
        data['up'] = select("SELECT * FROM doctor WHERE doctor_id='%s'" % did)

    if 'update' in request.form:
        fname = request.form['fname']
        lname = request.form['lname']
        place = request.form['place']
        phone = request.form['phone']
        email = request.form['email']
        quali = request.form['qualification']
        dep = request.form['dep']

        q_update = """UPDATE doctor 
                      SET dfirst_name='%s', dlast_name='%s', dplace='%s', dphone='%s', 
                          demail='%s', qualification='%s', department_id='%s' 
                      WHERE doctor_id='%s'""" % (fname, lname, place, phone, email, quali, dep, did)
        update(q_update)

        flash("✅ Doctor Updated Successfully")
        return redirect(url_for('hospital.hospital_managedoctors'))

    return render_template('hospitals_managedoctors.html', data=data)


@hospital.route('/hospital_view_rating')
def hospital_view_rating():

	data={}
	did=request.args['did']
	q="SELECT * FROM `rating` inner join patients using(patient_id) where doctor_id='%s'"%(did)
	print("llllllllllllllll",q)
	res=select(q)
	data['rate']=res
	# print(data['rate'])
	return render_template('hospital_view_rating.html',data=data)



@hospital.route('/hospital_manage_shedule',methods=['get','post'])
def hospital_manage_shedule():

	data={}
	did=request.args['did']
	data['did']=did
	q="SELECT * FROM `scheduling`  where doctor_id='%s'"%(did)
	res=select(q)
	data['shedule']=res


	if 'submit' in request.form:

		ft=request.form['ft']
		tt=request.form['tt']
		
		q="INSERT INTO scheduling VALUES(NULL,'%s','%s','%s')"%(did,ft,tt)
		print(q)
		id=insert(q)
		flash("ADDED SUCCEFULLY...")
		return redirect(url_for('hospital.hospital_manage_shedule',did=did))

	if 'action' in request.args:
		action=request.args['action']
		shid=request.args['shid']
	else:
		action=None
	if action=='delete':
			q="delete from scheduling where scheduling_id='%s'"%(shid)
			delete(q)
			flash("Deleted succesfully")
			return redirect(url_for('hospital.hospital_manage_shedule',did=did))
	if action=='update':
			r="select * from scheduling where scheduling_id='%s'"%(shid)
			data['up']=select(r)
	if 'update' in request.form: 
		ft=request.form['ft']
		tt=request.form['tt']
		shid=request.args['shid']
		q="update scheduling set ftime='%s',ttime='%s' where scheduling_id='%s'"%(ft,tt,shid)
		update(q)
		flash("UPDATED SUCCEFULLY...")
		return redirect(url_for('hospital.hospital_manage_shedule',did=did))	
	return render_template('hospital_manage_shedule.html',data=data)



@hospital.route('/hospital_blood_donationcamp',methods=['get','post'])
def hospital_blood_donationcamp():
	data={}
	q="SELECT * FROM `blooddonation`"  
	res=select(q)
	data['view']=res

	if 'submit' in request.form:
		place=request.form['place']
		date=request.form['date']
		ft=request.form['ft']
		tt=request.form['tt']
		q="insert into blooddonation values(null,'%s','%s','%s','%s')"%(place,date,ft,tt)
		insert(q)
		flash("ADD SUCCEFULLY...")
		return redirect(url_for('hospital.hospital_blood_donationcamp'))
	if 'action' in request.args:
		action=request.args['action']
		b_id=request.args['b_id']
	else:
		action=None
	if action=='delete':
			q="delete from blooddonation where blooddonation_id='%s'"%(b_id)
			delete(q)
			flash("Deleted succesfully")
			return redirect(url_for('hospital.hospital_blood_donationcamp'))
	if action=='update':
			r="select * from blooddonation where blooddonation_id='%s'"%(b_id)
			data['up']=select(r)
	if 'update' in request.form: 
		place=request.form['place']
		date=request.form['date']
		ft=request.form['ft']
		tt=request.form['tt']
		q="update blooddonation set place='%s',date='%s', fromtime='%s',tofrom='%s' where blooddonation_id='%s'"%(place,date,ft,tt,b_id)
		update(q)
		flash("UPDATED SUCCEFULLY...")
		return redirect(url_for('hospital.hospital_blood_donationcamp'))


	return render_template('hospital_blood_donationcamp.html',data=data)



@hospital.route('/hospital_managelab',methods=['get','post'])
def hospital_managelab():

	data={}

	q="SELECT * FROM `lab`"  
	res=select(q)
	data['lab']=res

	# q="SELECT * FROM `departments`"
	# res=select(q)
	# data['dept']=res

	if 'submit' in request.form:
		name=request.form['name']
		detail=request.form['detail']

		q1="INSERT INTO `lab` VALUES(null,'%s','%s','%s')"%(session['hid'],name,detail)
		insert(q1)
		flash("Added Successfully.....")
		return redirect(url_for('hospital.hospital_managelab'))
	
	if 'action' in request.args:
		action=request.args['action']
		lid=request.args['lid']
	else:
		action=None
	if action == 'delete':
		q="delete from lab where lab_id='%s'"%(lid)
		delete(q)
		flash("DELETED SUCCEFULLY...")
		return redirect(url_for('hospital.hospital_managelab'))
	if action == 'update':
		e="select * from lab where lab_id='%s'"%(lid)
		data['up']=select(e)
	if 'update' in request.form:
		name=request.form['name']
		detail=request.form['detail']

		q="update lab set name='%s',details='%s' where lab_id='%s'"%(name,detail,lid)
		update(q)
		flash("UPDATED SUCCEFULLY...")
		return redirect(url_for('hospital.hospital_managelab'))
	return render_template('hospital_manage_lab.html',data=data)



@hospital.route('/hospital_manageambulance',methods=['get','post'])
def hospital_manageambulance():

	data={}

	q="SELECT * FROM `ambulance`"  
	res=select(q)
	data['lab']=res

	# q="SELECT * FROM `departments`"
	# res=select(q)
	# data['dept']=res

	if 'submit' in request.form:
		name=request.form['name']
		detail=request.form['detail']
		phone=request.form['phone']
		reg=request.form['reg']
		q1="INSERT INTO `ambulance` VALUES(null,'%s','%s','%s','%s','%s')"%(session['hid'],name,detail,phone,reg)
		insert(q1)
		flash("Added Successfully.....")
		return redirect(url_for('hospital.hospital_manageambulance'))
	
	if 'action' in request.args:
		action=request.args['action']
		aid=request.args['aid']
	else:
		action=None
	if action == 'delete':
		q="delete from ambulance where Ambulance_id='%s'"%(aid)
		delete(q)
		flash("DELETED SUCCEFULLY...")
		return redirect(url_for('hospital.hospital_manageambulance'))
	if action == 'update':
		e="select * from ambulance where Ambulance_id='%s'"%(aid)
		data['up']=select(e)
	if 'update' in request.form:
		name=request.form['name']
		detail=request.form['detail']
		phone=request.form['phone']
		reg=request.form['reg']

		q="update ambulance set Ambulance='%s',Details='%s',phone='%s',Regnum='%s'"%(name,detail,phone,reg)
		update(q)
		flash("UPDATED SUCCEFULLY...")
		return redirect(url_for('hospital.hospital_manageambulance'))
	return render_template('hospital_manageambulance.html',data=data)




@hospital.route('/hospital_manage_nurses',methods=['get','post'])
def hospital_manage_nurses():
    data={}
    qtr="select * from nurse"
    data['view']=select(qtr)
    
    
    if 'action' in request.args:
        action=request.args['action']
        nur_id=request.args['nur_id']
    else:
        action=None
    if action=='delete':
        qe="delete from nurse where nurse_id='%s' "%(nur_id)
        delete(qe)
        return redirect(url_for('hospital.hospital_manage_nurses'))
    
    
    if action=='edit':
        qe="select * from nurse where nurse_id='%s' "%(nur_id)
        data['up']=select(qe)
        
    if 'update' in request.form:
        Name=request.form['Name']
        Gender=request.form['Gender']
        Phone=request.form['Nursephone']
        
        qtr="update nurse set nurse_name='%s',gender='%s',phone='%s' where nurse_id='%s' "%(Name,Gender,Phone,nur_id)
        update(qtr)
        return redirect(url_for('hospital.hospital_manage_nurses'))
        

    
    if 'submit' in request.form:
        Name=request.form['NurseName']
        Gender=request.form['Gender']
        Phone=request.form['Nursephone']
        
        Username=request.form['username']
        Password=request.form['password']
    
        qr="insert into login values(null,'%s','%s','nurse')"%(Username,Password)
        res=insert(qr)
        qr="insert into nurse values(null,'%s','%s','%s','0','%s')"%(Name,Gender,Phone,res)
        insert(qr)
    return render_template('hospital_manage_nurses.html',data=data)


@hospital.route('/hospital_manage_ward',methods=['get','post'])
def hospital_manage_ward():
    data={}
    qtr="select * from ward"
    data['view']=select(qtr)
    
    
    if 'action' in request.args:
        action=request.args['action']
        ward_id=request.args['ward_id']
    else:
        action=None
    if action=='delete':
        qe="delete from ward where ward_id='%s' "%(ward_id)
        delete(qe)
        return redirect(url_for('hospital.hospital_manage_ward'))
    
    if 'submit' in request.form:
        WardName=request.form['Name']

        qr="insert into ward values(null,'%s','0')"%(WardName)
        insert(qr)
    return render_template('hospital_manage_ward.html',data=data)


@hospital.route('/hospital_assign_ward',methods=['get','post'])
def hospital_assign_ward():
    data={}
    qtr="select * from ward"
    data['view']=select(qtr)
    
    if 'action' in request.args:
        action=request.args['action']
        ward_id=request.args['ward_id']
    else:
        action=None
        
    mtr="select * from doctors"
    data['doc_view']=select(mtr)
    
    if 'action' in request.args:
        action=request.args['action']
        doctor_id=request.args['doctor_id']
    else:
        action=None        
        
    ptr="select * from nurse"
    data['nurse_view']=select(ptr)
    
    if 'action' in request.args:
        action=request.args['action']
        nurse_id=request.args['nurse_id']
    else:
        action=None    
        
    if 'submit' in request.form:
        ward_id=request.form['ward_id']
        doctor_id=request.form['doctor_id']
        nurse_id=request.form['nurse_id']
        assigned_date=request.form['assigned_date']
        te="insert into ward_assignment values(null,'%s','%s','%s','%s')"%(nurse_id,ward_id,doctor_id,assigned_date)
        insert(te)
        
    qtr="select * from ward_assignment inner join ward using (ward_id) inner join doctors using (doctor_id) inner join nurse using (nurse_id)"
    data['assign_view']=select(qtr)

    return render_template('hospital_assign_ward.html',data=data)

