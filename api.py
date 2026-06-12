from flask import *
from database import *
import uuid
import base64
# from newrsa import *



import smtplib      
from email.mime.text import MIMEText
from flask_mail import Mail

# import DataDuplication as dd
# from core import *
import uuid 
import google.generativeai as genai
import os
from google.generativeai.types import HarmCategory, HarmBlockThreshold


import numpy as np
from sentence_transformers import SentenceTransformer
from math import log


api=Blueprint('api',__name__)

# ------------------ Load lightweight embeddings model ------------------
embed_model = SentenceTransformer('all-MiniLM-L6-v2')  # embeddings model

# ------------------ Cosine similarity helper ------------------
def cosine_sim(a, b):
    if np.linalg.norm(a) == 0 or np.linalg.norm(b) == 0:
        return 0
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))

# ------------------ Flask route ------------------
@api.route('/myViewdoctors', methods=['GET', 'POST'])
def myViewdoctors():
    data = {}
    hids = request.args.get('hids')  # Hospital ID filter

    # ------------------ Fetch doctors ------------------
    q = f"""
    SELECT 
        doctor.doctor_id,
        
        doctor.dfirst_name,
        doctor.dlast_name,
        doctor.dplace,
        doctor.dphone,
        doctor.d_photo,
        doctor.qualification,
        doctor.department_id,
        departments.department_name,
        IFNULL(AVG(rating.rate),0) AS avg_rating,
        COUNT(rating.rating_id) AS review_count
    FROM doctor
    INNER JOIN departments USING(department_id)
    LEFT JOIN rating ON rating.doctor_id = doctor.doctor_id
    WHERE doctor.hospital_id='{hids}'
    GROUP BY doctor.doctor_id
    """
    doctors = select(q)
    if not doctors:
        data['status'] = 'failed'
        data['method'] = 'Viewdoctors'
        return str(data)

    # ------------------ Process reviews for each doctor ------------------
    for doc in doctors:
        doctor_id = doc['doctor_id']
        q_reviews = f"SELECT review, rate FROM rating WHERE doctor_id='{doctor_id}'"
        reviews = select(q_reviews)

        # Skip if no reviews
        if not reviews:
            doc['text_score'] = 0
            doc['recommend_score'] = float(doc.get('avg_rating', 0))
            doc['badge'] = "Recommended"
            continue

        # Build weighted embeddings
        embeddings = []
        weights = []
        for r in reviews:
            text = r.get('review', '').strip()
            rate = float(r.get('rate', 0))
            if text:
                emb = embed_model.encode(text)  # Use embed_model, not 'model'
                embeddings.append(emb)
                weights.append(rate)

        if embeddings:
            embeddings = np.array(embeddings)
            weights = np.array(weights) / np.sum(weights)  # normalize
            weighted_avg_emb = np.average(embeddings, axis=0, weights=weights)
        else:
            weighted_avg_emb = np.zeros(embed_model.get_sentence_embedding_dimension())

        # Compute text score using cosine similarity
        if len(embeddings) > 1:
            sims = []
            for i in range(len(embeddings)):
                for j in range(i + 1, len(embeddings)):
                    sims.append(cosine_sim(embeddings[i], embeddings[j]))
            text_score = np.mean(sims) * 5  # scale 0-5
        else:
            text_score = 5  # only one review, full score

        doc['text_score'] = round(text_score, 2)

        # ------------------ Final recommendation score ------------------
        avg_rating = float(doc.get('avg_rating', 0))
        review_count = int(doc.get('review_count', 0))
        recommend_score = 0.5 * avg_rating + 0.3 * log(1 + review_count) + 0.2 * text_score
        doc['recommend_score'] = round(recommend_score, 2)

        # ------------------ Catchy Badge Assignment ------------------
        if recommend_score >= 4.5:
            doc['badge'] = "🌟 Doctor of the Year"
        elif recommend_score >= 4.0:
            doc['badge'] = "💎 Top Choice"
        elif recommend_score >= 3.5:
            doc['badge'] = "👍 Highly Recommended"
        elif recommend_score >= 3.0:
            doc['badge'] = "✨ Recommended"
        else:
            doc['badge'] = "🩺 Worth a Visit"


    # ------------------ Sort doctors by recommendation ------------------
    doctors.sort(key=lambda x: x['recommend_score'], reverse=True)

    # ------------------ Return response ------------------
    data['status'] = 'success'
    data['data'] = doctors
    data['method'] = 'Viewdoctors'
    return str(data)





# from math import log

# @api.route('/myViewdoctors', methods=['GET', 'POST'])
# def myViewdoctors():
#     data = {}
#     hids = request.args.get('hids')

#     q = f"""
#     SELECT 
#         doctor.*,
#         departments.department_name,
#         IFNULL(AVG(rating.rate), 0) AS avg_rating,
#         COUNT(rating.rating_id) AS review_count
#     FROM doctor
#     INNER JOIN departments USING(department_id)
#     LEFT JOIN rating ON rating.doctor_id = doctor.doctor_id
#     WHERE doctor.hospital_id='{hids}'
#     GROUP BY doctor.doctor_id
#     """
#     res = select(q)

#     if res:
#         # Calculate recommendation score
#         for r in res:
#             avg_rating = float(r.get("avg_rating", 0))
#             review_count = int(r.get("review_count", 0))
#             r["recommend_score"] = avg_rating * log(1 + review_count)

#             # Add a category badge
#             if r["recommend_score"] >= 4.0:
#                 r["badge"] = "Most Recommended"
#             elif r["avg_rating"] >= 3.5:
#                 r["badge"] = "High Rating"
#             else:
#                 r["badge"] = "Recommended"

#         # Sort by recommend_score descending
#         res.sort(key=lambda x: x["recommend_score"], reverse=True)

#         data['status'] = 'success'
#         data['data'] = res
#     else:
#         data['status'] = 'failed'

#     data['method'] = 'Viewdoctors'
#     return str(data)












GENAI_API_KEY = "AIzaSyAndkSWc91FWYHWFiqvG4WwTJP3h16ze8s" 






# --- CONFIGURATION ---
# GENAI_API_KEY = "dsfdhbfehbferferbf"  # Replace with your actual key
genai.configure(api_key=GENAI_API_KEY)
SYSTEM_PROMPT = (
    "You are 'Sara', a specialized Medical Assistant AI. "
    "Your purpose is to provide general health education and medical information. "
    "STRICT RULES:\n"
    "1. Do not recommend specific brand names or dosages.\n"
    "2. You may discuss general classes of medication (e.g., 'Antihistamines for allergies') "
    "to educate the user on how treatments generally work.\n"
    "3. Focus on lifestyle advice, symptom explanations, and the importance of professional care.\n"
    "4. If a user presents emergency symptoms (chest pain, stroke signs), "
    "immediately tell them to call emergency services.\n"
    "5. Always add the required disclaimer."
)



# Add this to your model configuration
model = genai.GenerativeModel(
    model_name="gemini-2.5-flash",
    system_instruction=SYSTEM_PROMPT,
    safety_settings={
        HarmCategory.HARM_CATEGORY_HARASSMENT: HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        # This helps ensure the AI doesn't give dangerous medical instructions
        HarmCategory.HARM_CATEGORY_HATE_SPEECH: HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
    }
)

# model = genai.GenerativeModel(
#     model_name="gemini-2.5-flash",
#     system_instruction=SYSTEM_PROMPT
# )

@api.route('/user_chat_ai_bot', methods=['GET'])
def user_chat_ai_bot():
    return render_template('chatbot.html')
@api.route('/chat_api', methods=['POST'])
def chat_api():
    try:
        data = request.get_json()
        user_message = data.get("message", "").strip()

        if not user_message:
            return jsonify({"reply": "Please ask a medical-related question."})

        # Generate response from Gemini
        response = model.generate_content(user_message)

        reply_text = response.text.strip()

        return jsonify({"reply": reply_text})

    except Exception as e:
        print("Chatbot Error:", e)
        return jsonify({
            "reply": "Sorry, I’m having trouble responding right now. Please try again later.\n\n"
                     "*Disclaimer: I am a Chat Bot, not a doctor. Please consult a healthcare professional.*"
        })



@api.route('/getnumber')
def getnumber():
	data={}
	# lid=request.args['lid']
	# lati=request.args['lati']
	# longi=request.args['longi']
	# q="select * from contacts where women_id=(select women_id from women where log_id='%s')"%(lid)
	q="select * from hospitals "
	print(q)
	res=select(q)
	# q1="SELECT *,(3959 * ACOS ( COS ( RADIANS('%s') ) * COS( RADIANS( latitude) ) * COS( RADIANS( longitude ) - RADIANS('%s') ) + SIN ( RADIANS('%s') ) * SIN( RADIANS( latitude ) ))) AS user_distance FROM zone_officer HAVING user_distance <40 ORDER BY user_distance ASC " %(lati,longi,lati)
	# res1=select(q1)
	if res:
		data['status']="success"
		data['phone']=res[0]['phone']
	else:
		data['status']="failed"
	data['method']="getnumber"
	return str(data)

@api.route('/login',methods=['get','post'])
def login():
    data={}
    
    username = request.args['username']
    password = request.args['password']
    q="SELECT * from login where username='%s' and password='%s'" % (username,password)
    res = select(q)
    print(res)
    if res :
        q="SELECT * from patients where login_id='%s' " % (res[0]['login_id'])
        res1 = select(q)
        print(res1)
        if res1:
            data['status']  = 'success'
            data['data'] = res
            data['phone'] = res1[0]['phone']
        else:
            data['status']='failed'
    else:
        data['status']  = 'failed'
    data['method']='login'
    return  str(data)


@api.route('/userregister',methods=['get','post'])
def userregister():

    data = {}

    fname=request.args['fname']
    lname=request.args['lname']
    
    place=request.args['place']
    phone=request.args['phone']
    mail=request.args['email']
    dob=request.args['dob']
    gender=request.args['gender']
    uname=request.args['uname']
    passw=request.args['pass']

    q="insert into login values(null,'%s','%s','patient')"%(uname,passw)
    id=insert(q)

    q="insert into patients values(null,'%s','%s','%s','%s','%s','%s','%s','%s')" %(id,fname,lname,dob,gender,place,phone,mail)
    insert(q)
    data['status']='success'
    data['method']='userregister'
    
    return str(data)


@api.route('/Viewhospitals',methods=['get','post'])
def Viewhospitals():
    data={}  
    q="SELECT * from hospitals"
    res = select(q)
    print(res)

    if res :
        data['status']  = 'success'
        data['data'] = res
        
    else:
        data['status']  = 'failed'
    data['method']='Viewhospitals'
    return  str(data)







# @api.route('/myViewdoctors',methods=['get','post'])
# def myViewdoctors():
#     data={}
#     hids=request.args['hids']
#     q="SELECT * FROM doctor  INNER JOIN `departments` USING(`department_id`) WHERE `doctor`.`hospital_id`='%s'"%(hids)
#     res = select(q)
#     print(res)
#     if res :
#         data['status']  = 'success'
#         data['data'] = res    
#     else:
#         data['status']  = 'failed'
#     data['method']='Viewdoctors'
#     return  str(data)

@api.route('/viewschedules', methods=['get','post'])
def viewschedules():
    data = {}

    did = request.args['did']
    date = request.args['date']

    q = """
        SELECT s.scheduling_id, s.ftime, s.ttime,
        IF(a.appointment_id IS NULL, 'free', 'booked') AS status
        FROM scheduling s
        LEFT JOIN appointments a 
        ON s.scheduling_id = a.scheduling_id
        AND a.appointment_date = '%s'
        AND a.doctor_id = '%s'
        WHERE s.doctor_id = '%s'
    """ % (date, did, did)

    res = select(q)

    data['status'] = 'success'
    data['data'] = res
    return str(data)
@api.route('/makeappointment', methods=['get','post'])
def makeappointment():
    data = {}

    did = request.args['did']
    date = request.args['date']
    lid = request.args['lid']
    sid = request.args['sid']

    image_id = session.get('image_id', 0)

    q = """
        INSERT INTO appointments 
        VALUES (NULL, '%s', '%s', '%s', '%s', 'pending', '%s')
    """ % (did, lid, date, sid, image_id)

    insert(q)

    data['status'] = 'success'
    data['method'] = 'makeappointment'
    return str(data)


@api.route('/viewbloodcamp',methods=['get','post'])
def viewbloodcamp():

    data = {}

    q="select * from blooddonation"
    res = select(q)
    print(res)
    if res :
        data['status']  = 'success'
        data['data'] = res
        
    else:
        data['status']  = 'failed'
    data['method']='viewbloodcamp'
    return  str(data)


@api.route('/viewappointment',methods=['get','post'])
def viewappointment():
    data={}
    
    lid=request.args['lid']
    q="SELECT *,CONCAT(dfirst_name,' ',dlast_name) AS doctors FROM `doctor` INNER JOIN `appointments` ON `appointments`.`doctor_id`=`doctor`.`doctor_id` INNER JOIN `payment`  USING(`appointment_id`) INNER JOIN `scheduling` USING(`scheduling_id`) where patient_id=(select patient_id from patients where login_id='%s') ORDER BY `appointments`.`appointment_id` DESC" %(lid)
    res = select(q)
    print(res)
    if res :
        data['status']  = 'success'
        data['data'] = res
        
    else:
        data['status']  = 'failed'
    data['method']='viewappointment'
    return  str(data)


@api.route('/medicaldetails/',methods=['get','post'])
def medicaldetails():

    data = {}
    data['status']="success"
    data['method']='medicaldetails'
    image=request.files['image']
    lid=request.form['lid']
    q="select * from patients where login_id='%s'" %(lid)
    res=select(q)
    print(res,"=================")


    path="static/uploads/"+str(uuid.uuid4())+image.filename
    image.save(path)


        # dd.upload (data, image.filename,res[0]['patient_id'],'0')
    # file,val,keys=encrypt(path)
    q="INSERT INTO `medical_records`VALUES(NULL,'%s','0','doctor','%s',NOW())"%(res[0]['patient_id'],path)

    id=insert(q)
    
    return str(data)



@api.route('/Viewrequestedforreports',methods=['get','post'])
def Viewrequestedforreports():
    data={}
    
    lid=request.args['login_id']
    q="SELECT *,concat(first_name,' ',last_name) as doctors from requests inner join doctor using(doctor_id) where  medical_record_id IN (select medical_record_id from medical_records where patient_id=(select patient_id from patients where login_id='%s'))" %(lid)
    
    print(q)
    res = select(q)
    print(res)
    if res :
        data['status']  = 'success'
        data['data'] = res
        
    else:
        data['status']  = 'failed'
    data['method']='Viewrequestedforreports'
    return  str(data)


@api.route('/requestaccepted',methods=['get','post'])
def requestaccepted():

    data = {}

    mid=request.args['mid']
    did=request.args['did']
    rid=request.args['rid']


    q="insert into shared values(null,'%s','%s')" %(mid,did)
    insert(q)
    q="update requests set status='Accepted' where request_id='%s'" %(rid)
    update(q)
    data['status']='success'
    data['method']='requestaccepted'
    
    return str(data)

@api.route('/requestremoved',methods=['get','post'])
def requestremoved():

    data = {}

    rid=request.args['rid']

    q="update requests set status='Rejected' where request_id='%s'" %(rid)
    update(q)
    data['status']='success'
    data['method']='requestremoved'
    
    return str(data)

@api.route('/chatdetail',methods=['get','post'])
def chatdetail():

    data = {}

    sender_id=request.args['sender_id']
    receiver_id=request.args['receiver_id']

    q="select * from  messages where (sender_id='%s' and receiver_id='%s') or (sender_id='%s' and receiver_id='%s')" %(sender_id,receiver_id,receiver_id,sender_id)
    res=select(q)
    data['status']='success'
    data['data']=res
    data['method']='chatdetail'
    
    return str(data)

@api.route('/chat',methods=['get','post'])
def chat():

    data = {}

    sender_id=request.args['sender_id']
    receiver_id=request.args['receiver_id']
    messages=request.args['details']

    q="insert into messages values(null,'%s','','%s','','%s',curdate())" %(sender_id,receiver_id,messages)
    insert(q)
    data['status']='success'
    data['method']='chat'
    
    return str(data)

@api.route('/usersendfeedback',methods=['get','post'])
def usersendfeedback():

    data = {}

    lid=request.args['lid']
    feed_des=request.args['feed_des']

    q="insert into complaints values(null,(select patient_id from patients where login_id='%s'),'%s','pending',curdate())" %(lid,feed_des)
    insert(q)
    data['status']='success'
    data['method']='usersendfeedback'
    
    return str(data)


@api.route('/userviewfeedback',methods=['get','post'])
def userviewfeedback():

    data = {}

    login_id=request.args['lid']

    q="SELECT * from complaints where patient_id=(select patient_id from patients where login_id='%s')" %(login_id)
    res=select(q)
    data['status']='success'
    data['data']=res
    data['method']='userviewfeedback'
    
    return str(data)

@api.route('/Viewdisease',methods=['get','post'])
def Viewdisease():

    data = {}
    q="SELECT * from diseases"
    res=select(q)
    data['status']='success'
    data['data']=res
    data['method']='Viewdisease'
    
    return str(data)

@api.route('/viewmedical',methods=['get','post'])
def viewmedical():

    data = {}
    lid=request.args['lid']
    q="""SELECT `medical_record_id`,`patient_id`,`medical_records`.`doctor_id`,`uploaded_by`,`file`,`date_time`,`key`,concat(`first_name`," ",`last_name`)as names from `medical_records` INNER JOIN `doctor` ON `medical_records`.`doctor_id`=`doctor`.`doctor_id` WHERE uploaded_by='doctor' and patient_id=(select patient_id from patients where login_id='%s') 
UNION
SELECT `medical_record_id`,`patient_id`,`medical_records`.`doctor_id`,`uploaded_by`,`file`,`date_time`,`key`,concat(`first_name`," ",`last_name`)as names FROM  `medical_records`  INNER JOIN `patients` USING(patient_id) WHERE uploaded_by='patient' and  patient_id=(select patient_id from patients where login_id='%s')"""  %(lid,lid)
    
    res=select(q)
    data['status']='success'
    data['data']=res
    data['method']='viewmedical'
    
    return str(data)



# @api.route('/Review',methods=['get','post'])
# def Review():
#     data={}
#     login_id=request.args['login_id']
#     doct_id=request.args['doct_id']
#     rate=request.args['rating']
#     review=request.args['review']
#     print(review)

#     q="select * from patients where login_id='%s'"%(login_id)
#     res=select(q)
#     q="select * from rating where patient_id='%s' and doctor_id='%s'"%(res[0]['patient_id'],doct_id)
#     res1=select(q)
#     if res1:
#         q="update rating set rate='%s', review='%s' where rating_id='%s'"%(rate,review,res1[0]['rating_id'])
#         id=update(q)
#     else:
#         q="insert into rating values(NULL,'%s','%s','%s','%s')"%(res[0]['patient_id'],rate,doct_id,review)
#         id=insert(q)
#     if id:
#         data['status']="success"
#         data['method']="Review"
#         data['data']=id
        
#     else:
#         data['status']="failed"
#         data['method']="Review"
#     return str(data)


@api.route('/Review', methods=['get','post'])
def Review():
    data = {}
    login_id = request.args['login_id']
    doct_id = request.args['doct_id']
    rate = request.args['rating']
    review = request.args['review']

    q = "select * from patients where login_id='%s'" % login_id
    res = select(q)

    if not res:
        data['status'] = "failed"
        data['method'] = "Review"
        return str(data)

    q = "insert into rating values(NULL,'%s','%s','%s','%s')" % (
        res[0]['patient_id'], rate, doct_id, review
    )
    id = insert(q)

    if id:
        data['status'] = "success"
    else:
        data['status'] = "failed"

    data['method'] = "Review"
    return str(data)


@api.route('/ViewReviews', methods=['get'])
def ViewReviews():
    data = {}
    doct_id = request.args['doct_id']

    q = """
    select p.first_name as name, r.rate, r.review
    from rating r
    join patients p on r.patient_id = p.patient_id
    where r.doctor_id='%s'
    order by r.rating_id desc
    """ % doct_id

    res = select(q)

    if res:
        data['status'] = "success"
        data['data'] = res
    else:
        data['status'] = "failed"

    data['method'] = "ViewReviews"
    return str(data)




@api.route('/ViewReview',methods=['get','post'])
def ViewReview():
    data={}
    login_id=request.args['login_id']
    doct_id=request.args['doct_id']
    q="select * from patients where login_id='%s'"%(login_id)
    res=select(q)
    q="select * from rating inner join doctor using(doctor_id) where doctor_id='%s' and patient_id='%s' "%(doct_id,res[0]['patient_id'])
    res=select(q)
    if res:
        data['status']="success"
        data['method']="ViewReview"
        data['data']=res[0]['rate']
    
        
    else:
        data['status']="failed"
        data['method']="ViewReview"
    return str(data)







@api.route('/Viewpriscrption', methods=['GET'])
def Viewpriscrption():

    data = {}
    aids = request.args.get('aids')

    q = """
    SELECT 
        p.prescription_id,
        p.date,
        GROUP_CONCAT(ms.take_time ORDER BY ms.take_time SEPARATOR ', ') AS take_time,
        pm.medicine_name,
        pm.medicine_form,
        pm.dose_quantity,
        pm.food_instruction,
        pm.frequency_type,
        pm.days,
        pm.notes
    FROM prescription p
    JOIN prescription_medicine pm 
        ON pm.prescription_id = p.prescription_id
    JOIN medicine_schedule ms 
        ON ms.medicine_id = pm.medicine_id
    WHERE p.appointment_id = %s
    GROUP BY pm.medicine_id
    """ % (aids)

    res = select(q)

    if res:
        data['status'] = 'success'
        data['data'] = res
    else:
        data['status'] = 'failed'
        data['data'] = []

    data['method'] = 'Viewpriscrption'
    return data



@api.route('/payment',methods=['get','post'])
def payment():
    data={}
    did = request.args['doctor_id']
    date = request.args['date']
    lid = request.args['lid']
    sid = request.args['schedule_id']
    image_id = session.get('image_id', 0)
    amounts=request.args['amount']
    dept=request.args['dept']

    q = """
        INSERT INTO appointments 
        VALUES (NULL, '%s',(select patient_id from patients where login_id='%s'), '%s', '%s', 'paid', '%s','%s')
    """ % (did, lid, date, sid, image_id,dept)
    res=insert(q)
    q="insert into payment values(null,'%s',curdate(),'paid','%s')"%(res,amounts)
    insert(q)
    
    
    data['status']='success'
    data['method']='payment'
    
    return str(data)

   

@api.route('/Viewdocandschedule')
def Viewdocandschedule():
    data={}
    hid=request.args['hid']
    q="SELECT *,concat(first_name,' ',last_name) as dname from doctor where hospital_id='%s'"%(hid)
    res = select(q)
    print(res)
    if res :
        data['status']  = 'success'
        data['data'] = res    
    else:
        data['status']  = 'failed'
    data['method']='Viewdocandschedule'
    return  str(data)
 


@api.route('/Viewsymptoms',methods=['get','post'])
def Viewsymptoms():

    data = {}
    q="SELECT * from diseases inner join symtoms using(disease_id)"
    res=select(q)
    data['status']='success'
    data['data']=res
    data['method']='Viewsymptoms'
    
    return str(data)


def findval(s):
    # print("=====================",s)
    if s=="Yes":
        out=1
    else:
        out=0
    return out







@api.route('/Mpayment',methods=['get','post'])
def Mpayment():
    data={}
    rids=request.args['request_id']
    aids=request.args['appoint_id']
    amounts=request.args['amounts']
    print(amounts)
    q="insert into payment values(null,'%s','%s','pharmacyfee',curdate())"%(aids,amounts)
    insert(q)
    e="update request1 set status='paid' where request_id='%s'"%(rids)
    update(e)
    data['status']='success'
    data['method']='Mpayment'
    
    return str(data)
# @api.route('/Viewnotification_alaram', methods=['GET'])
# def Viewnotification_alaram():

#     data = {}
#     lid = request.args.get('lid')

#     q = """
#     SELECT 
#         pm.medicine_id,
#         pm.medicine_name,
#         pm.medicine_form,
#         pm.dose_quantity,
#         pm.food_instruction,
#         pm.frequency_type,
#         pm.days,
#         pm.notes,
#         pm.start_date,
#         ms.take_time,
#         md.taken_date
#     FROM medicine_dates md
#     JOIN prescription_medicine pm 
#         ON pm.medicine_id = md.medicine_id
#     JOIN medicine_schedule ms 
#         ON ms.medicine_id = pm.medicine_id
#     JOIN prescription p
#         ON p.prescription_id = pm.prescription_id
#     JOIN appointments a
#         ON a.appointment_id = p.appointment_id
#     WHERE a.patient_id = (
#         SELECT patient_id 
#         FROM patients 
#         WHERE login_id = '%s'
#     )
#     AND md.taken_date = CURDATE()
#     ORDER BY 
#         STR_TO_DATE(
#             SUBSTRING_INDEX(ms.take_time, ' - ', 1),
#             '%%h:%%i %%p'
#         )
#     """ % (lid)

#     res = select(q)
#     print(q)

#     if res:
#         data['status'] = 'success'
#         data['data'] = res
#     else:
#         data['status'] = 'failed'
#         data['data'] = []

#     data['method'] = 'Viewnotification_alaram'
#     return data

from datetime import datetime

@api.route('/Viewnotification_alaram', methods=['GET'])
def Viewnotification_alaram():
    data = {}
    lid = request.args.get('lid')

    # Simpler query - just get today's medicines
    q = """
    SELECT 
        pm.medicine_id,
        pm.medicine_name,
        pm.medicine_form,
        pm.dose_quantity,
        pm.food_instruction,
        pm.frequency_type,
        pm.days,
        pm.notes,
        pm.start_date,
        ms.take_time,
        md.taken_date
        
    FROM medicine_dates md
    JOIN prescription_medicine pm 
        ON pm.medicine_id = md.medicine_id
    JOIN medicine_schedule ms 
        ON ms.medicine_id = pm.medicine_id
    JOIN prescription p
        ON p.prescription_id = pm.prescription_id
    JOIN appointments a
        ON a.appointment_id = p.appointment_id
    WHERE a.patient_id = (
        SELECT patient_id 
        FROM patients 
        WHERE login_id = '%s'
    )
    AND md.taken_date = CURDATE()
    """ % (lid)

    res = select(q)
    print("=" * 80)
    print("Raw Result:", res)
    print("=" * 80)

    if res:
        # Process results in Python for better time handling
        current_time = datetime.now()
        processed_medicines = []
        
        for med in res:
            try:
                # Extract time from "01:58 PM - After Lunch" format
                time_str = med['take_time'].split(' - ')[0].strip()
                
                # Parse time (e.g., "01:58 PM")
                med_time = datetime.strptime(time_str, '%I:%M %p')
                
                # Combine with today's date for comparison
                med_datetime = current_time.replace(
                    hour=med_time.hour,
                    minute=med_time.minute,
                    second=0,
                    microsecond=0
                )
                
                # Calculate time difference in minutes
                time_diff = (med_datetime - current_time).total_seconds() / 60
                
                # Add processed fields
                med['time_only'] = time_str
                med['medicine_datetime'] = med_datetime.strftime('%Y-%m-%d %H:%M:%S')
                med['time_diff_minutes'] = int(time_diff)
                med['time_status'] = 'UPCOMING' if time_diff > 0 else 'PASSED'
                
                processed_medicines.append(med)
                
            except Exception as e:
                print(f"Error processing medicine {med.get('medicine_id')}: {e}")
                # Add medicine anyway with default values
                med['time_only'] = med['take_time']
                med['time_diff_minutes'] = 999999
                med['time_status'] = 'UNKNOWN'
                processed_medicines.append(med)
        
        # Sort: Upcoming medicines first (by time), then passed medicines
        upcoming = sorted(
            [m for m in processed_medicines if m['time_status'] == 'UPCOMING'],
            key=lambda x: x['time_diff_minutes']
        )
        
        passed = sorted(
            [m for m in processed_medicines if m['time_status'] == 'PASSED'],
            key=lambda x: abs(x['time_diff_minutes'])
        )
        
        # Combine: upcoming first, then passed
        sorted_medicines = upcoming + passed
        
        data['status'] = 'success'
        data['data'] = sorted_medicines
        
        # Get next upcoming medicine
        if upcoming:
            next_med = upcoming[0]
            data['next_medicine'] = next_med
            data['message'] = f"Next: {next_med['medicine_name']} at {next_med['time_only']}"
            data['countdown_minutes'] = next_med['time_diff_minutes']
        else:
            data['next_medicine'] = None
            data['message'] = 'All medicines for today completed'
            data['countdown_minutes'] = 0
            
    else:
        data['status'] = 'failed'
        data['data'] = []
        data['message'] = 'No medicines scheduled for today'
        data['next_medicine'] = None
        data['countdown_minutes'] = 0

    data['method'] = 'Viewnotification_alaram'
    
    print("=" * 80)
    print("Final Response:", data)
    print("=" * 80)
    
    return jsonify(data)